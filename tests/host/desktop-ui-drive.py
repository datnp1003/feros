#!/usr/bin/env python3
"""desktop-ui-drive.py — QEMU gate for the Desktop UI round
(docs/DESKTOP-UI.md). Boots the Desktop edition on a fresh
image, completes the first-time setup wizard in the GUI
(root password + alice/secret1, DHCP default; docs/SETUP.md),
then drives the GUI with QMP mouse + monitor sendkey: hover,
Tab/Shift+Tab focus, sign-in failure and success (real
SYS_AUTH), launcher -> Files (list, Vietnamese UTF-8 filename
in /home, error modal), Terminal
(real /bin/sh over stdio pipe), Settings (real values).
Screendump pixel probes + serial log lines.
Dumps land in build/desktop-ui/."""
import importlib.util, os, sys, time

spec = importlib.util.spec_from_file_location(
    "phasee_drive",
    os.path.join(os.path.dirname(__file__), "phasee-drive.py"))
pe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pe)
pe.OUT = "build/desktop-ui"

Results, Guest, pixel = pe.Results, pe.Guest, pe.pixel
NAVY = (14, 26, 43)
WALL_60 = (7, 19, 38)   # wallpaper.png pixel (60,60)
WALL_512 = (9, 24, 44)  # wallpaper.png pixel (512,300)
WINDOW = (34, 52, 74)
TITLE = (46, 74, 104)
TASKBAR = (10, 20, 32)
ACCENT = (200, 90, 46)
SECONDARY = (143, 163, 184)
WHITE = (255, 255, 255)
LIST_BG = (22, 38, 58)

def click(g, x, y):
    g.mouse_abs(x, y)
    time.sleep(0.4)
    g.mouse_button_qmp(True)
    time.sleep(0.4)
    g.mouse_button_qmp(False)
    time.sleep(0.8)

KEYMAP = {"/": "slash", "-": "minus", ".": "dot", " ": "spc",
          "_": "shift-minus"}
def type_text(g, text):
    for ch in text:
        g.monitor(f"sendkey {KEYMAP.get(ch, ch)}")
        time.sleep(0.12)
    time.sleep(0.5)

def key(g, name):
    g.monitor(f"sendkey {name}")
    time.sleep(0.5)

def region_count(ppm, x0, y0, x1, y1, colour):
    n = 0
    for y in range(y0, y1):
        for x in range(x0, x1):
            if pixel(ppm, x, y) == colour:
                n += 1
    return n


def region_bright(ppm, x0, y0, x1, y1):
    # Anti-aliased Inter glyphs may have no pixel at the exact
    # foreground colour (e.g. '*' at 13px peaks below full alpha),
    # so text-presence probes count bright pixels instead.
    n = 0
    for y in range(y0, y1):
        for x in range(x0, x1):
            if sum(pixel(ppm, x, y)) > 400:
                n += 1
    return n

def wait_ppm(g, name, pred, timeout=40):
    """Poll screendumps until pred(ppm) or timeout; returns ppm.
    Region presents under TCG take seconds; fixed sleeps flake."""
    ppm = None
    end = time.time() + timeout
    while time.time() < end:
        ppm = g.screendump(name)
        if pred(ppm):
            return ppm
        time.sleep(1)
    return ppm

def region_diff(p1, p2, x0, y0, x1, y1):
    n = 0
    for y in range(y0, y1):
        for x in range(x0, x1):
            if pixel(p1, x, y) != pixel(p2, x, y):
                n += 1
    return n

def main():
    kernel = sys.argv[1] if len(sys.argv) > 1 else \
        "build/desktop/feros-desktop.elf"
    disk = sys.argv[2] if len(sys.argv) > 2 else \
        "build/desktop/feros-desktop.img"
    r = Results()
    g = Guest(kernel, disk, "ui")
    try:
        r.note(g.wait_for("edition: desktop", 30), "boot edition desktop")
        r.note(g.wait_for("desktop: assets wallpaper=1 icons=4095", 180),
               "wallpaper+icons loaded")
        # Fresh image: first-time setup wizard before sign-in.
        r.note(g.wait_for("desktop: setup screen up", 180),
               "setup screen up on fresh image")
        ppm = g.screendump("ui-00-setup")
        r.note(pixel(ppm, 740, 120) == WINDOW, "setup panel colour",
               str(pixel(ppm, 740, 120)))
        # Step 1: root password + confirm (Enter = Next).
        type_text(g, "rootpass1")
        key(g, "tab")
        type_text(g, "rootpass1")
        key(g, "ret")
        time.sleep(1)
        # Step 2: first user alice/secret1.
        type_text(g, "alice")
        key(g, "tab")
        type_text(g, "secret1")
        key(g, "tab")
        type_text(g, "secret1")
        key(g, "ret")
        time.sleep(1)
        # Step 3: hostname "feros" prefilled, DHCP default;
        # Tab to FINISH and apply.
        for _ in range(4):
            key(g, "tab")
        key(g, "ret")
        r.note(g.wait_for("desktop: sign-in screen up", 180),
               "sign-in screen up after setup")
        r.note(b"setup complete user=alice" in g.buf,
               "GUI setup complete")
        time.sleep(1)
        # Sign-in starts with alice prefilled and focus on the
        # password field; clear both for the focus probes below.
        click(g, 512, 344)
        for _ in range(16):
            g.monitor("sendkey backspace")
            time.sleep(0.05)
        time.sleep(1)
        ppm = g.screendump("ui-01-signin")
        r.note(pixel(ppm, 60, 60) == WALL_60, "sign-in wallpaper",
               str(pixel(ppm, 60, 60)))
        r.note(pixel(ppm, 330, 214) == WINDOW, "sign-in panel colour",
               str(pixel(ppm, 330, 214)))
        r.note(pixel(ppm, 360, 344) == NAVY, "username input colour",
               str(pixel(ppm, 360, 344)))
        r.note(pixel(ppm, 360, 466) == TITLE, "sign-in button colour",
               str(pixel(ppm, 360, 466)))
        r.note(pixel(ppm, 512, 750) != TASKBAR,
               "no taskbar before sign-in", str(pixel(ppm, 512, 750)))
        # Keyboard focus starts on username (white inner border),
        # Tab moves to password, Shift+Tab moves back.
        r.note(pixel(ppm, 345, 333) == WHITE,
               "username focused (white border)",
               str(pixel(ppm, 345, 333)))
        key(g, "tab")
        ppm = wait_ppm(g, "ui-02-tab",
                       lambda p: pixel(p, 345, 397) == WHITE)
        r.note(pixel(ppm, 345, 397) == WHITE,
               "Tab focuses password", str(pixel(ppm, 345, 397)))
        key(g, "shift-tab")
        ppm = wait_ppm(g, "ui-03-shifttab",
                       lambda p: pixel(p, 345, 333) == WHITE)
        r.note(pixel(ppm, 345, 333) == WHITE,
               "Shift+Tab focuses username", str(pixel(ppm, 345, 333)))
        # Hover over the sign-in button: secondary border.
        g.mouse_abs(512, 466)
        ppm = wait_ppm(g, "ui-04-hover",
                       lambda p: pixel(p, 345, 449) == SECONDARY)
        r.note(pixel(ppm, 345, 449) == SECONDARY,
               "hover border on sign-in button",
               str(pixel(ppm, 345, 449)))
        # Empty submit shows the empty-fields error.
        click(g, 512, 466)
        ppm = wait_ppm(g, "ui-05-empty",
                       lambda p: region_count(p, 344, 428, 560, 440, ACCENT) > 10)
        r.note(region_count(ppm, 344, 428, 560, 440, ACCENT) > 10,
               "empty-fields error shown")
        # Wrong password: generic failure, password cleared.
        click(g, 512, 344)
        type_text(g, "alice")
        key(g, "tab")
        type_text(g, "wrong1")
        ppm = g.screendump("ui-06-masked")
        stars = region_bright(ppm, 352, 398, 420, 418)
        r.note(stars > 5, "password masked with stars", f"{stars}px")
        key(g, "ret")
        r.note(g.wait_for("desktop: sign-in failed", 120),
               "wrong password rejected")
        ppm = wait_ppm(g, "ui-07-failed",
                       lambda p: region_count(p, 344, 428, 480, 440, ACCENT) > 10)
        r.note(region_count(ppm, 344, 428, 480, 440, ACCENT) > 10,
               "Sign in failed shown")
        stars = region_bright(ppm, 356, 398, 460, 418)
        r.note(stars == 0, "password cleared after failure",
               f"{stars}px")
        r.note(b"wrong1" not in g.buf, "password never logged")
        # Correct password (focus is back on password field).
        type_text(g, "secret1")
        key(g, "ret")
        r.note(g.wait_for("desktop: signed in user=alice uid=1000", 120),
               "sign-in success as alice")
        ppm = wait_ppm(g, "ui-08-desktop",
                       lambda p: pixel(p, 512, 750) == TASKBAR)
        r.note(pixel(ppm, 512, 750) == TASKBAR, "taskbar after sign-in",
               str(pixel(ppm, 512, 750)))
        r.note(pixel(ppm, 60, 60) == WALL_60, "desktop wallpaper")
        # Launcher -> Files.
        click(g, 68, 748)
        ppm = wait_ppm(g, "ui-09-launcher",
                       lambda p: pixel(p, 200, 714) == WINDOW)
        r.note(pixel(ppm, 200, 714) == WINDOW, "launcher menu shown",
               str(pixel(ppm, 200, 714)))
        click(g, 118, 674)
        r.note(g.wait_for("desktop: files listed /home/alice", 60),
               "files listed home")
        ppm = wait_ppm(g, "ui-10-files-home",
                       lambda p: pixel(p, 700, 94) == TITLE)
        r.note(pixel(ppm, 700, 94) == TITLE, "files title bar",
               str(pixel(ppm, 700, 94)))
        r.note(pixel(ppm, 700, 400) == LIST_BG, "files list background",
               str(pixel(ppm, 700, 400)))
        # Navigate to /etc via the navigation pane.
        click(g, 216, 219)
        r.note(g.wait_for("desktop: files listed /etc", 60),
               "files listed /etc")
        time.sleep(1)
        ppm = g.screendump("ui-11-files-etc")
        entries = region_bright(ppm, 320, 180, 750, 560)
        r.note(entries > 50, "files entries rendered", f"{entries}px")
        # Vietnamese filename: /home holds the seeded UTF-8 sample
        # "Ti\u1ebfng Vi\u1ec7t.txt" (mkferfs).  Navigate by typing
        # the ASCII path; the name itself must render with stacked
        # diacritics, not '?'/.notdef boxes.
        click(g, 484, 128)
        for _ in range(24):
            g.monitor("sendkey backspace")
            time.sleep(0.05)
        type_text(g, "/home")
        key(g, "ret")
        r.note(g.wait_for("desktop: files listed /home", 60),
               "files listed /home")
        # Entries: alice (DIR) row 0, Vietnamese file row 1
        # (byte order before readme.txt); name text at x=344,
        # baseline 213.  The stacked circumflex+acute of U+1EBF
        # inks at y 199..201, above cap height: '?' and .notdef
        # boxes put no bright pixel in that band.
        # Wait for the /home entry rows themselves: the serial
        # log line lands while an older frame is still up (the
        # "Loading..." frame, whose ink also falls in the
        # tone-mark band, or the previous /etc listing).  /home
        # has 5 entries (alice, the Vietnamese sample, dtest.txt,
        # persist.txt, readme.txt), so row 5 is empty there but
        # populated in /etc, and the Vietnamese name row only
        # passes 100 bright px once entries present.
        ppm = wait_ppm(
            g, "ui-11b-files-vietnamese",
            lambda p: region_bright(p, 344, 197, 470, 216) > 100
            and region_bright(p, 344, 270, 470, 288) == 0)
        marks = region_bright(ppm, 344, 197, 470, 202)
        r.note(marks >= 2, "Vietnamese diacritics rendered",
               f"{marks}px in tone-mark band")
        name_px = region_bright(ppm, 344, 197, 470, 216)
        r.note(name_px > 100, "Vietnamese filename rendered",
               f"{name_px}px")
        # Error path: nonexistent folder -> modal dialog.
        click(g, 484, 128)
        for _ in range(24):
            g.monitor("sendkey backspace")
            time.sleep(0.05)
        type_text(g, "/nonexistent")
        key(g, "ret")
        r.note(g.wait_for("desktop: files cannot open folder", 60),
               "files error logged")
        ppm = wait_ppm(g, "ui-12-error-modal",
                       lambda p: pixel(p, 312, 300) == ACCENT)
        r.note(pixel(ppm, 312, 300) == ACCENT, "error modal border",
               str(pixel(ppm, 312, 300)))
        r.note(pixel(ppm, 400, 380) == WINDOW, "error modal body",
               str(pixel(ppm, 400, 380)))
        # Modal retains focus: clicking Files nav does nothing.
        click(g, 216, 183)
        ppm = g.screendump("ui-13-modal-retained")
        r.note(pixel(ppm, 312, 300) == ACCENT,
               "modal retained after outside click")
        key(g, "esc")
        ppm = wait_ppm(g, "ui-14-modal-closed",
                       lambda p: pixel(p, 312, 300) != ACCENT)
        r.note(pixel(ppm, 312, 300) != ACCENT, "Esc closes modal",
               str(pixel(ppm, 312, 300)))
        # Launcher -> Terminal, run real shell commands.
        click(g, 68, 748)
        click(g, 118, 694)
        r.note(g.wait_for("desktop: terminal connected", 90),
               "terminal shell connected")
        ppm = wait_ppm(g, "ui-15-terminal",
                       lambda p: pixel(p, 200, 200) == NAVY)
        r.note(pixel(ppm, 200, 200) == NAVY, "terminal output background",
               str(pixel(ppm, 200, 200)))
        click(g, 512, 604)
        type_text(g, "echo hello-feros")
        key(g, "ret")
        time.sleep(3)
        ppm2 = g.screendump("ui-16-terminal-echo")
        diff = region_diff(ppm, ppm2, 136, 124, 880, 560)
        r.note(diff > 100, "terminal echo output rendered",
               f"{diff}px differ")
        type_text(g, "id")
        key(g, "ret")
        ppm3 = wait_ppm(
            g, "ui-17-terminal-id",
            lambda p: region_diff(ppm2, p, 136, 124, 880, 560) > 50,
            timeout=90)
        diff = region_diff(ppm2, ppm3, 136, 124, 880, 560)
        r.note(diff > 50, "terminal id output rendered (uid=1000 shell)",
               f"{diff}px differ")
        # Launcher -> Settings, real values + category switch.
        click(g, 68, 748)
        click(g, 118, 714)
        r.note(g.wait_for("desktop: settings shown cat=0", 60),
               "settings display shown")
        ppm = wait_ppm(g, "ui-18-settings",
                       lambda p: pixel(p, 140, 130) == TITLE)
        r.note(pixel(ppm, 140, 130) == TITLE,
               "settings Display category selected",
               str(pixel(ppm, 140, 130)))
        content = region_count(ppm, 336, 124, 880, 420, (232, 238, 244))
        r.note(content > 100, "settings values rendered",
               f"{content}px")
        click(g, 224, 187)
        r.note(g.wait_for("desktop: settings shown cat=3", 60),
               "settings network shown")
        time.sleep(1)
        ppm = g.screendump("ui-19-settings-network")
        content = region_count(ppm, 336, 124, 880, 420, (232, 238, 244))
        r.note(content > 50, "network values rendered", f"{content}px")
        # Taskbar switch back to Files, then close the window.
        click(g, 226, 748)
        ppm = wait_ppm(g, "ui-20-back-to-files",
                       lambda p: pixel(p, 700, 400) == LIST_BG)
        r.note(pixel(ppm, 700, 400) == LIST_BG,
               "taskbar switches to Files")
        click(g, 889, 94)
        ppm = wait_ppm(g, "ui-21-closed",
                       lambda p: pixel(p, 512, 300) == WALL_512)
        r.note(pixel(ppm, 512, 300) == WALL_512, "window closed to desktop",
               str(pixel(ppm, 512, 300)))
    finally:
        g.close("ui")
    return r.summary("desktop-ui")

if __name__ == "__main__":
    sys.exit(main())
