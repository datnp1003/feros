#!/usr/bin/env python3
"""edition.py — FerOS edition declarations (FEROS.md §17, Phase B).

An edition is a TOML declaration (editions/<name>.toml) listing the
kernel modules and user-space packages for that image. This tool is
the registry of known names plus the validator and the generators
the build uses:

  edition.py validate <decl.toml>
      Validate only. Exit 0 = valid (planned components warn on
      stderr); exit 1 = unknown/duplicate/missing-required/
      dependency error, with the offending name in the message.
  edition.py emit-shell <decl.toml>
      Validate, then print shell assignments scripts/build.sh evals:
      EDITION_NAME, EDITION_MODULES, EDITION_PACKAGES (space lists,
      planned components excluded), EDITION_PLANNED (space list of
      planned names declared but not built), EDITION_HTTPD_AUTOSTART
      (true/false), EDITION_NET (true/false).
  edition.py generate-kernel <decl.toml> <kernel/main.fer> <out.fer>
      Validate, then write a copy of the kernel source with the
      EDITION_* config constants rewritten from the declaration.
      This is the module-selection mechanism: the generated source
      is what Ferra compiles, so e.g. omitting "networking" yields
      EDITION_NET=false and the kernel never initialises virtio-net
      or the TCP/IP stack; httpd_autostart=false yields
      EDITION_HTTPD_AUTOSTART=false and /bin/httpd is not loaded at
      boot. The monolith's code for a disabled module is still in
      the image (no dead-code elimination is claimed — see
      PHASE-B.md); it is not initialised or run.
  edition.py manifest <decl.toml>
      Validate, then print the edition manifest text installed as
      /etc/edition in the FerFS image (also saved next to the build
      artifacts). Planned components are listed as MISSING.

Registry statuses:
  required  kernel module / package every edition must declare
  optional  implemented; may be omitted (genuinely not built/run)
  planned   declared in FEROS.md §17 but NOT implemented yet
            (Phase E GUI). Declaring one is allowed so the Desktop
            declaration can exist today, but the build warns, the
            manifest lists it MISSING, and nothing is installed.
            Anything not in the registry at all is a build error.
"""
import re
import sys
import tomllib

# name -> (status, requires, description)
KERNEL_MODULES = {
    "serial":     ("required", [], "COM1 serial driver (IRQ4)"),
    "timer":      ("required", [], "PIT timer ~100 Hz + scheduler tick"),
    "keyboard":   ("required", [], "PS/2 keyboard driver (IRQ1)"),
    "virtio-blk": ("required", [], "virtio-blk disk driver"),
    "ferfs":      ("required", ["virtio-blk"], "FerFS filesystem"),
    "vfs":        ("required", ["ferfs"], "VFS + devfs + ELF loader"),
    "virtio-net": ("optional", [], "virtio-net NIC driver"),
    "networking": ("optional", ["virtio-net"],
                   "TCP/IP stack (Ethernet/ARP/IPv4/ICMP/UDP/TCP)"),
    "virtio-gpu": ("optional", [], "virtio-gpu framebuffer driver (Phase E)"),
}

PACKAGES = {
    "shell":     ("required", [], "kernel-embedded init shell (no disk file)"),
    "hello":     ("optional", [], "/bin/hello (user/hello.fer)"),
    "args":      ("optional", [], "/bin/args (user/args.fer)"),
    "nettest":   ("optional", ["networking"], "/bin/nettest (user/nettest.fer)"),
    "dnstest":   ("optional", ["networking"], "/bin/dnstest (user/dnstest.fer)"),
    "netlisten": ("optional", ["networking"],
                  "/bin/netlisten (user/netlisten.fer)"),
    "httpd":     ("optional", ["networking"],
                  "/bin/httpd + /etc/httpd.conf + /www + /www2 (user/httpd.fer)"),
    "crashy":    ("optional", [],
                  "/bin/crashy test daemon (Phase C service gate)"),
    "sh":        ("optional", [], "/bin/sh user-space shell (Phase C)"),
    "login":     ("optional", ["sh"], "/bin/login console login (Phase C)"),
    "useradd":   ("optional", [], "/bin/useradd create user (Phase C)"),
    "passwd":    ("optional", [], "/bin/passwd change password (Phase C)"),
    "setup":     ("optional", ["login", "sh"],
                  "/bin/setup first-time setup wizard (console session "
                  "leader until accounts exist; Desktop GUI wizard "
                  "shares its core)"),
    "ferra-pkg": ("optional", [], "/bin/ferra-pkg package manager (Phase C)"),
    "fw":        ("optional", ["networking"], "/bin/fw firewall tool (Phase C)"),
    "cron":      ("optional", [], "/bin/cron cron daemon (Phase C)"),
    "dhcp":      ("optional", ["networking"], "/bin/dhcp DHCP client (Phase D)"),
    "resolve":   ("optional", ["networking"], "/bin/resolve DNS resolver (Phase D)"),
    "v6test":    ("optional", ["networking"], "/bin/v6test IPv6 test program (Phase D)"),
    "httpsd":    ("optional", ["networking"], "/bin/httpsd TLS 1.3 HTTPS server (Phase D)"),
    "sshd":      ("optional", ["networking"], "/bin/sshd SSH-2 server (Phase D)"),
    "fail2ban":  ("optional", ["networking"], "/bin/fail2ban auth ban daemon (Phase D)"),
    "cryptotest": ("optional", [], "/bin/cryptotest crypto vectors + big file (Phase D)"),
    "guitest":   ("optional", ["virtio-gpu"],
                  "/bin/guitest Phase E gate program (tests/guitest/)"),
    "display-server": ("optional", ["virtio-gpu"],
                       "/bin/display-server compositor service (Phase E)"),
    "desktop":   ("optional", ["display-server"],
                  "/bin/desktop shell client (gui/desktop/ + gui/apps/ + gui/ui/)"),
    "gui-apps":  ("optional", ["display-server"],
                  "/bin/gui-apps second GUI client window (gui/apps/)"),
}

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")


class EditionError(Exception):
    pass


def load(path):
    try:
        with open(path, "rb") as f:
            decl = tomllib.load(f)
    except FileNotFoundError:
        raise EditionError(f"edition declaration not found: {path}")
    except tomllib.TOMLDecodeError as e:
        raise EditionError(f"{path}: invalid TOML: {e}")

    ed = decl.get("edition", {})
    name = ed.get("name", "")
    if not isinstance(name, str) or not NAME_RE.match(name):
        raise EditionError(f"{path}: [edition] name must match {NAME_RE.pattern}")
    modules = decl.get("kernel", {}).get("modules")
    packages = decl.get("packages", {}).get("include")
    if not isinstance(modules, list) or not all(isinstance(m, str) for m in modules):
        raise EditionError(f"{path}: [kernel] modules must be a list of strings")
    if not isinstance(packages, list) or not all(isinstance(p, str) for p in packages):
        raise EditionError(f"{path}: [packages] include must be a list of strings")
    autostart = decl.get("services", {}).get("httpd_autostart", False)
    if not isinstance(autostart, bool):
        raise EditionError(f"{path}: [services] httpd_autostart must be true/false")
    for section in decl:
        if section not in ("edition", "kernel", "packages", "services"):
            raise EditionError(f"{path}: unknown section [{section}]")

    def check(names, registry, kind):
        seen = set()
        for n in names:
            if n in seen:
                raise EditionError(f"{path}: duplicate {kind} '{n}'")
            seen.add(n)
            if n not in registry:
                known = ", ".join(sorted(registry))
                raise EditionError(
                    f"{path}: unknown {kind} '{n}' (known {kind}s: {known})")
        for n, (status, _req, _desc) in registry.items():
            if status == "required" and n not in seen:
                raise EditionError(
                    f"{path}: required {kind} '{n}' is not declared")
        return seen

    mod_set = check(modules, KERNEL_MODULES, "kernel module")
    pkg_set = check(packages, PACKAGES, "package")

    # Dependencies: a declared component's requirements must also be
    # declared (planned requirements of planned components included,
    # so the Desktop declaration states its full Phase E chain).
    declared = mod_set | pkg_set
    for names, registry, kind in ((modules, KERNEL_MODULES, "kernel module"),
                                  (packages, PACKAGES, "package")):
        for n in names:
            for req in registry[n][1]:
                if req not in declared:
                    raise EditionError(
                        f"{path}: {kind} '{n}' requires '{req}', "
                        f"which is not declared")
    if autostart and "httpd" not in pkg_set:
        raise EditionError(
            f"{path}: httpd_autostart=true requires the httpd package")
    if autostart and "networking" not in mod_set:
        raise EditionError(
            f"{path}: httpd_autostart=true requires the networking module")

    planned = [n for n in modules if KERNEL_MODULES[n][0] == "planned"] + \
              [n for n in packages if PACKAGES[n][0] == "planned"]
    return {
        "name": name,
        "description": ed.get("description", ""),
        "modules": [m for m in modules if KERNEL_MODULES[m][0] != "planned"],
        "packages": [p for p in packages if PACKAGES[p][0] != "planned"],
        "planned": planned,
        "httpd_autostart": autostart,
        "net": "networking" in mod_set and "virtio-net" in mod_set,
        "gpu": "virtio-gpu" in mod_set,
    }


def warn_planned(ed):
    for n in ed["planned"]:
        print(f"warning: edition '{ed['name']}': '{n}' is planned "
              f"(Phase E) and NOT implemented — not built, not installed; "
              f"listed MISSING in /etc/edition", file=sys.stderr)


def manifest(ed):
    lines = [
        f"FerOS edition: {ed['name']}",
        f"description: {ed['description']}",
        "kernel modules: " + " ".join(ed["modules"]),
        "packages: " + " ".join(ed["packages"]),
        f"httpd_autostart: {str(ed['httpd_autostart']).lower()}",
    ]
    if ed["planned"]:
        lines.append("MISSING (planned, Phase E, not in this image): "
                     + " ".join(ed["planned"]))
    return "\n".join(lines) + "\n"


def generate_kernel(ed, src_path, out_path):
    with open(src_path) as f:
        src = f.read()
    subs = [
        (r'const EDITION_NAME: &str = "[^"]*";',
         f'const EDITION_NAME: &str = "{ed["name"]}";'),
        (r"const EDITION_NET: bool = (?:true|false);",
         f"const EDITION_NET: bool = {str(ed['net']).lower()};"),
        (r"const EDITION_HTTPD_AUTOSTART: bool = (?:true|false);",
         "const EDITION_HTTPD_AUTOSTART: bool = "
         f"{str(ed['httpd_autostart']).lower()};"),
        (r"const EDITION_GPU: bool = (?:true|false);",
         f"const EDITION_GPU: bool = {str(ed['gpu']).lower()};"),
    ]
    for pat, repl in subs:
        src, n = re.subn(pat, repl, src, count=1)
        if n != 1:
            raise EditionError(
                f"{src_path}: config constant matching /{pat}/ not found "
                f"exactly once — kernel/main.fer and tools/edition.py "
                f"are out of sync")
    header = (f"// GENERATED by tools/edition.py from the '{ed['name']}' "
              f"edition declaration — do not edit;\n"
              f"// edit kernel/main.fer and the declaration instead.\n")
    with open(out_path, "w") as f:
        f.write(header + src)


def main(argv):
    if len(argv) < 3:
        print(__doc__, file=sys.stderr)
        return 2
    cmd, decl_path = argv[1], argv[2]
    try:
        ed = load(decl_path)
        if cmd == "validate":
            warn_planned(ed)
            print(f"edition '{ed['name']}' OK: "
                  f"{len(ed['modules'])} kernel modules, "
                  f"{len(ed['packages'])} packages, "
                  f"{len(ed['planned'])} planned/missing")
        elif cmd == "emit-shell":
            warn_planned(ed)
            print(f"EDITION_NAME='{ed['name']}'")
            print(f"EDITION_MODULES='{' '.join(ed['modules'])}'")
            print(f"EDITION_PACKAGES='{' '.join(ed['packages'])}'")
            print(f"EDITION_PLANNED='{' '.join(ed['planned'])}'")
            print(f"EDITION_HTTPD_AUTOSTART='{str(ed['httpd_autostart']).lower()}'")
            print(f"EDITION_NET='{str(ed['net']).lower()}'")
        elif cmd == "generate-kernel":
            if len(argv) != 5:
                print("usage: edition.py generate-kernel <decl> <src> <out>",
                      file=sys.stderr)
                return 2
            generate_kernel(ed, argv[3], argv[4])
            print(f"generated {argv[4]} for edition '{ed['name']}' "
                  f"(net={str(ed['net']).lower()}, "
                  f"httpd_autostart={str(ed['httpd_autostart']).lower()})")
        elif cmd == "manifest":
            sys.stdout.write(manifest(ed))
        else:
            print(f"unknown command: {cmd}", file=sys.stderr)
            return 2
    except EditionError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
