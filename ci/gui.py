"""Short, unattended Peerstep integration test on a fresh job-local display."""
from hashlib import sha256
import os
from pathlib import Path
import re
import signal
import secrets
import subprocess as sp
from time import monotonic, sleep

ROOT = Path.cwd()
OUT = Path(os.environ["PEERSTEP_EVIDENCE"])
assert ROOT == Path(os.environ["PEERSTEP_DIR"]) and os.environ["CI"] == "1"
assert os.environ["DISPLAY"].startswith(":") and Path.home() == ROOT / "home"
assert Path(os.environ["XAUTHORITY"]).is_relative_to(ROOT)


def empty_session_keyring():
    # The test has a private D-Bus and a brand-new tmpfs home. Never connect
    # to an existing keyring. No password is read, persisted or passed in argv.
    if (ROOT != Path("/tmp/peerstep") or os.getuid() != 1000 or
            not Path("/.dockerenv").exists() or not os.environ.get("DBUS_SESSION_BUS_ADDRESS") or
            (Path.home() / ".local/share/keyrings").exists()):
        raise RuntimeError("A clean container and fresh session are required")
    sp.run(["gnome-keyring-daemon", "--daemonize", "--components=secrets", "--unlock"],
           input=secrets.token_hex(32).encode("ascii"), stdout=sp.DEVNULL,
           check=True, timeout=8)
    # Check only that our isolated session owns the standard Secret Service name.
    reply = sp.check_output(["dbus-send", "--session", "--print-reply", "--dest=org.freedesktop.DBus",
                             "/org/freedesktop/DBus", "org.freedesktop.DBus.NameHasOwner",
                             "string:org.freedesktop.secrets"], timeout=5)
    if b"boolean true" not in reply:
        raise RuntimeError("No empty session keyring provider")


def x(*args, optional=False):
    return sp.run(["xdotool", *map(str, args)], check=not optional,
                  text=True, stdout=sp.PIPE, stderr=sp.DEVNULL if optional else None,
                  timeout=5).stdout.strip()


def visible_windows():
    # Only windows of the signed application launched in our process group.
    found = []
    for wid in x("search", "--onlyvisible", "--name", ".*", optional=True).split():
        pid = x("getwindowpid", wid, optional=True)
        if not pid.isdigit():
            continue
        try:
            if os.getpgid(int(pid)) != app.pid:
                continue
        except ProcessLookupError:
            continue
        info = x("getwindowgeometry", "--shell", wid, optional=True)
        geo = dict(re.findall(r"(\w+)=(\d+)", info))
        w, h = int(geo.get("WIDTH", 0)), int(geo.get("HEIGHT", 0))
        if w >= 300 and h >= 48:
            found.append((w*h, wid, w, h))
    return found


def window():
    found = visible_windows()
    if not found:
        return None
    active = x("getactivewindow", optional=True)
    return active if any(wid == active for _, wid, _, _ in found) else max(found)[1]


def focus_existing_launcher(current, windows):
    # An already visible first-run launcher can be behind the welcome
    # carousel. Never dismiss the latter or send input to login controls.
    candidates = [wid for _, wid, w, h in windows
                  if wid != current and (w, h) == (892, 720)]
    if len(candidates) != 1:
        return False
    x("windowactivate", candidates[0])
    sleep(0.7)
    return window() == candidates[0]


def wait_window(seconds):
    limit = monotonic() + seconds
    while monotonic() < limit:
        wid = window()
        if wid:
            return wid
        sleep(0.7)
    raise RuntimeError("No visible Boltex window")


def visible_size(wid, still=False):
    # XGetImage requires the entire requested area to fit on the display.
    # The full-size settings view may retain the smaller launcher's origin.
    sw, sh = map(int, x("getdisplaygeometry").split())
    for attempt in range(3):
        if window() != wid:
            raise RuntimeError("Unexpected application window")
        pos = dict(re.findall(r"(\w+)=(-?\d+)", x("getwindowgeometry", "--shell", wid)))
        px, py, w, h = (int(pos[k]) for k in ("X", "Y", "WIDTH", "HEIGHT"))
        print("App rectangle", px, py, w, h, "on", sw, sh)
        if w > sw or h > sh or min(w, h) < 1:
            raise RuntimeError("Application larger than the isolated display")
        if 0 <= px <= sw-w and 0 <= py <= sh-h:
            return w, h
        # Allow only the measured two-pixel Openbox border in an OCR
        # still. The test video must use the complete window.
        if still and (w, h) == (sw, sh) and (px, py) == (2, 2):
            return w-2, h-2
        if attempt == 0:
            x("windowmove", wid, 0, 0)
        sleep(0.6)
    raise RuntimeError("Application outside the isolated display")


def observe(label, wid=None):
    wid = wid or wait_window(5)
    if window() != wid:
        raise RuntimeError("Unexpected focus change")
    # Boltex resizes the same X11 window from a compact bar to a full panel.
    # Open a fresh capture for this XID. A cached GTK foreign surface
    # can keep the old bounds (892 x 720) after expanding the settings.
    width, height = visible_size(wid, still=True)
    image = OUT / ("step-" + label + ".png")
    sp.run(["ffmpeg", "-v", "error", "-nostdin", "-f", "x11grab", "-framerate", "10",
            "-window_id", wid, "-video_size", f"{width}x{height}", "-i", os.environ["DISPLAY"],
            "-frames:v", "1", "-threads", "1", "-y", str(image)], check=True, timeout=6)
    if not image.is_file() or image.stat().st_size == 0:
        raise RuntimeError("No frame received for the application window")
    # Read the PNG directly with libavcodec. The extracted GTK packages
    # have no post-install loader cache. Only the OCR input is enlarged.
    raw = sp.check_output(["ffmpeg", "-v", "error", "-nostdin", "-i", str(image),
                           "-s", f"{width*2}x{height*2}", "-threads", "1",
                           "-c:v", "png", "-f", "image2pipe", "-"], timeout=6)
    if raw[:8] != b"\x89PNG\r\n\x1a\n":
        raise RuntimeError("No PNG data for text recognition")
    tsv = sp.check_output(["tesseract", "stdin", "stdout", "--psm", "11", "tsv"],
                          input=raw, timeout=10, stderr=sp.DEVNULL).decode()
    words = []
    for line in tsv.splitlines()[1:]:
        fields = line.split("\t")
        if len(fields) == 12 and fields[11].strip():
            a, b, w, h = map(int, fields[6:10])
            words.append((fields[11].strip().lower(), (2*a+w)//4, (2*b+h)//4))
    print(label, width, height, len(words), "visible words")
    return wid, words


def text(words):
    return " ".join(w[0] for w in words)


def click(state, labels):
    wid, words = state
    if wid != window():
        return False
    for match in labels:
        for word, px, py in reversed(words):
            if word.strip(".,:!()") == match:
                x("mousemove", "--window", wid, px, py, "click", 1)
                sleep(1.3)
                return True
    return False


def key(*keys):
    if not window():
        raise RuntimeError("No application window for input")
    x("key", "--clearmodifiers", *keys)


def query(shortcut):
    key("ctrl+a")
    x("type", "--delay", "70", "=peerstep plan " + shortcut)
    sleep(0.5)
    key("Return")
    sleep(2.6)


def content_ready(words):
    # A visible GTK menu does not imply the launcher web view has painted.
    menu = {"boltex", "bolt", "edit", "view", "file", "help", "window"}
    return any(len(word) >= 3 and word not in menu for word, _, _ in words)


def launcher_ready(words, width):
    # The large welcome carousel can appear transiently before the
    # local desktop is ready. It has no launcher controls.
    label = text(words)
    if width > 1080 or "sign in" in label or "keychain" in label:
        return False
    return bool(re.search("search|reaching|ctrl alt|anywhere|customize|quick note|page capture", label))


def startup():
    sleep(8)
    restored = False
    summoned = False
    reloaded = False
    for attempt in range(10):
        sleep(3)
        if not window():
            # A global toggle can hide the splash instead of opening the launcher.
            # Never send the shortcut again while a visible window is transitioning.
            if restored:
                wait_window(6)
            else:
                restored = True
                x("key", "ctrl+alt+space")
                sleep(1.5)
                wait_window(8)
        state = observe("startup-" + str(attempt))
        geometry = x("getwindowgeometry", "--shell", state[0])
        width = int(re.search(r"WIDTH=(\d+)", geometry).group(1))
        if content_ready(state[1]) and launcher_ready(state[1], width):
            return state
        # Reload only on the explicit first-run recovery screen, at most once.
        if width == 1440 and "HEIGHT=816" in geometry.splitlines():
            words = text(state[1])
            if "trouble starting" in words and "cache" in words and "reload" in words:
                if reloaded:
                    raise RuntimeError("Startup recovery failed after a single Reload Boltex")
                button = [(v, a, b) for v, a, b in state[1]
                          if 645 < a < 790 and 450 < b < 497]
                if not click((state[0], button), ["reload", "boltex"]):
                    raise RuntimeError("No identifiable application recovery button")
                reloaded = True
                sleep(3)
                continue
        # OCR can split or omit the sign-in button. Use only the observed
        # welcome geometry for this check, independent of button text.
        if width == 1440 and "HEIGHT=816" in geometry.splitlines() and attempt >= 1:
            windows = visible_windows()
            print("Visible application sizes", [(w, h) for _, _, w, h in windows])
            if focus_existing_launcher(state[0], windows):
                foreground = observe("foreground-launcher")
                if launcher_ready(foreground[1], 892):
                    return foreground
            if (not summoned and len(windows) == 1 and not restored
                    and windows[0][1] == state[0] and attempt == 1):
                # Official local shortcut shown by the first-run tour.
                # Individual use is account-free. Never use a login button.
                summoned = True
                print("Requesting the local launcher with the tour shortcut")
                x("key", "ctrl+alt+space")
                sleep(1)
                continue
            if attempt >= 3:
                break
        print("Waiting for the local launcher, no account controls used")
    raise RuntimeError("Local launcher unavailable. No sign-in or import attempted.")


def tour_controls(words, width, height):
    # Bounds observed in the 1.0.5 Linux first-run panel. Do not interact with
    # account, capture or integration controls when layout or text is unknown.
    if (width, height) != (892, 720):
        return None
    if ("reaching boltex" in words or "press ctrl alt space" in words
            or ("customize" in words and "anywhere" in words)):
        return 709, 170
    if "page capture" in words and "settings" in words and "turn" in words:
        return 853, 617
    return None


def offers_install(words):
    return ("peerstep" in words and "install" in words
            and "search everywhere" not in words and "file:///" not in words)


def pair_position(words, left, right):
    # Tesseract's sparse mode may report text out of reading order.
    for first, x1, y1 in words:
        if first.strip(".,:") not in left:
            continue
        for other, x2, y2 in words:
            if other.strip(".,:") == right and 10 < x2-x1 < 95 and abs(y2-y1) <= 9:
                return x2, y2
    return None


def settings_screen(label):
    if "sign in with" in label or "keychain access" in label:
        return "stop"
    if re.search("sections|personalization|desktop app|window settings|system integration|boltex apps", label):
        return "settings"
    if re.search("search everything|quick note|hide tips|/notes|needs attention|mail and calendar", label):
        return "home"
    return "unknown"


def stable_settings(label):
    for attempt in range(2):
        key("ctrl+comma")
        sleep(1.6 if attempt == 0 else 2.6)
        state = observe(label + str(attempt))
        kind = settings_screen(text(state[1]))
        print("Surface after shortcut:", kind)
        if kind == "settings":
            sleep(0.6)
            state = observe(label + "-settled" + str(attempt))
            if settings_screen(text(state[1])) == "settings":
                return state
        if settings_screen(text(state[1])) != "home":
            break
        # The launcher may regain focus after first-run prompts. Restore
        # focus to its search box only on the known, compact home screen.
        geom = x("getwindowgeometry", "--shell", state[0])
        if "WIDTH=892" not in geom:
            break
        x("mousemove", "--window", state[0], 219, 125, "click", 1)
        sleep(0.6)
    return state


def rail_point(words):
    # Anchor the hover to the keyboard row in the two observed desktop layouts.
    for word, px, py in words:
        if word.strip(":") == "keyboard" and 140 < py < 480:
            if 100 <= px <= 155:
                return 26, py + 89
            if 166 <= px <= 235:
                return 92, py + 122
    return None


def device_header(words):
    for word, px, py in words:
        if word != "apps" or px < 140 or py < 250:
            continue
        row = {v for v, x0, y0 in words if 0 < x0-px < 170 and abs(y0-py) < 10}
        if {"on", "this", "device"} <= row:
            return px, py
    return None


def expand_device(state):
    # Collapse only the gallery header, never an Add or Share button.
    if "gallery" in text(state[1]) and "approved" in text(state[1]):
        header = [(v, px, py) for v, px, py in state[1]
                  if v == "gallery" and 145 < px < 455 and 290 < py < 340]
        if click((state[0], header), ["gallery"]):
            state = observe("gallery-folded")
    point = device_header(state[1])
    if point and window() == state[0]:
        x("mousemove", "--window", state[0], *point, "click", 1)
        sleep(1.1)
        state = observe("personal-apps")
    return state


def pack_button(words):
    header = device_header(words)
    if not header:
        return None
    for word, px, py in words:
        if word != "install" or not 185 < py-header[1] < 290:
            continue
        row = {v for v, xx, yy in words if abs(yy-py) < 9 and -135 < xx-px < 125}
        if {"boltex", "pack", "reload"} <= row:
            return px, py
    return None


def verified_button(rgb):
    # A second check when sparse OCR joins adjacent labels. Match the
    # complete label and icon in two observed sidebar positions, not just
    # a button-shaped area. A layout or text change fails closed.
    if len(rgb) != 1440*960*3:
        return None
    for left in (339, 504):
        sample = b"".join(rgb[(1440*y+left)*3:(1440*y+left+144)*3] for y in range(610, 632))
        if sha256(sample).hexdigest() in {
                # The two official distributions use different font rendering.
                "320d212471a33bd11f925abd3faca4b38189358de8fbbae33dbafaabb89c0fe6",  # DEB
                "2d997843a17d00251df974610056aab31ea9215f6d3edbfafdca54e3cdeda721",  # AppImage
        }:
            return left+72, 621
    return None


def settings_import():
    state = stable_settings("settings")
    words = text(state[1])
    if settings_screen(words) != "settings":
        geom = x("getwindowgeometry", "--shell", state[0])
        if "WIDTH=892" not in geom or settings_screen(words) != "home":
            raise RuntimeError("No settings entry in the launcher")
        x("mousemove", "--window", state[0], 863, 126, "click", 1)
        sleep(1)
        if not click(observe("menu"), ["settings", "preferences"]):
            raise RuntimeError("Settings menu unavailable")
        sleep(1)
        state = observe("preferences")
    if "apps on this device" not in text(state[1]):
        # Hover first to identify the package icon without changing settings.
        hover = rail_point(state[1])
        rail = False
        if hover:
            x("mousemove", "--window", state[0], *hover)
            sleep(1.1)
            tip = observe("rail")
            if pair_position(tip[1], {"boltex", "bolt", "user"}, "apps"):
                x("click", 1)
                sleep(1.5)
                state = observe("rail-apps")
                rail = True
        opened = not rail and click(state, ["sections"])
        if not rail and not opened:
            # On the compact settings screen, use the observed button
            # next to Back only when the settings row is firmly located.
            point = next(((192, py) for word, px, py in state[1]
                          if word == "back" and 70 < px < 150 and 200 < py < 420), None)
            if point:
                x("mousemove", "--window", state[0], *point, "click", 1)
                sleep(1.2)
                opened = True
        if opened:
            state = observe("sections")
            if settings_screen(text(state[1])) == "home":
                state = stable_settings("reopened")
                if click(state, ["sections"]):
                    state = observe("section-list")
        # The narrow Linux layout uses a vertical icon rail. Use labelled
        # sections or their tooltips rather than a guessed position.
        target = pair_position(state[1], {"boltex", "bolt", "user"}, "apps")
        if not target and not rail:
            # The Settings search button is the first magnifier in its rail.
            # Query the settings list, not the global launcher or an account.
            if opened and settings_screen(text(state[1])) != "home":
                key("Escape")
                sleep(0.7)
                state = observe("settings-return")
            if settings_screen(text(state[1])) == "settings":
                anchor = rail_point(state[1])
                if anchor and ((anchor[0] == 26 and abs(anchor[1]-514) <= 8) or
                               (anchor[0] == 92 and abs(anchor[1]-403) <= 8)):
                    x("mousemove", "--window", state[0], anchor[0], 220 if anchor[0] == 26 else 99, "click", 1)
                    sleep(0.75)
                    state = observe("settings-search")
                    if "search" in text(state[1]) and settings_screen(text(state[1])) != "home":
                        x("type", "--delay", "60", "Boltex Apps")
                        sleep(0.9)
                        state = observe("matching-settings")
                        target = pair_position(state[1], {"boltex", "bolt", "user"}, "apps")
        if not rail:
            if not target:
                raise RuntimeError("Boltex Apps section unavailable")
            x("mousemove", "--window", state[0], *target, "click", 1)
            sleep(1.5)
            state = observe("apps")
    if not re.search("apps on this device|boltpack|drop.*pack|boltex apps", text(state[1])):
        raise RuntimeError("The personal pack import area is unavailable")
    state = expand_device(state)
    result = inspect_file(state, "peerstep")
    if rejected(result):
        # Close only the identified rejection dialog. Never confirm an
        # installation of the control, even if its review succeeds.
        if result[0] != window() or visible_size(result[0]) != (1440, 960):
            raise RuntimeError("Unexpected pack rejection layout")
        close = [(word, a, b) for word, a, b in result[1]
                 if word == "close" and 840 < a < 915 and 556 < b < 606]
        if not click((result[0], close), ["close"]):
            # The observed rejection dialog has a Close button at 878,580.
            if result[0] != window() or "bundle.json" not in text(result[1]):
                raise RuntimeError("Pack rejection could not be safely dismissed")
            x("mousemove", "--window", result[0], 878, 580, "click", 1)
            sleep(1)
        x("mousemove", "--window", result[0], 195, 390)
        sleep(1)
        panel = observe("control-panel", result[0])
        if rejected(panel):
            raise RuntimeError("Pack rejection still visible")
        comparison = inspect_file(panel, "control")
        if rejected(comparison):
            raise RuntimeError("Both Peerstep and the script-free control failed pack recognition")
        raise RuntimeError("Peerstep rejected. Control dialog saved for review. No installation attempted.")
    return result


def rejected(state):
    return bool(re.search("not_a_pack|no bundle.json|not a boltex pack", text(state[1])))


def inspect_file(state, name):
    if name not in ("peerstep", "control"):
        raise RuntimeError("Unknown test file")
    prefix = "" if name == "peerstep" else "control-"
    point = pack_button(state[1])
    screenshot = OUT / ("step-personal-apps.png" if not prefix else "step-control-panel.png")
    if not point and screenshot.is_file() and visible_size(state[0]) == (1440, 960):
        rgb = sp.check_output(["ffmpeg", "-v", "error", "-nostdin", "-i", str(screenshot),
                               "-pix_fmt", "rgb24", "-threads", "1", "-f", "rawvideo", "-"],
                              timeout=6)
        point = verified_button(rgb)
    if not point or window() != state[0]:
        raise RuntimeError("Local Install a Boltex pack button not found")
    x("mousemove", "--window", state[0], *point)
    sleep(0.45)
    x("click", 1)
    for _ in range(14):
        sleep(0.4)
        active = window()
        if active and active != state[0]:
            break
    print("Picker window sizes", [(w, h) for _, _, w, h in visible_windows()])
    chooser = observe(prefix + "file-picker")
    if chooser[0] == state[0] or not re.search(
            "open|select file|file name|recently used|cancel", text(chooser[1])):
        raise RuntimeError("No separate Boltex file picker")
    key("ctrl+l")
    sleep(0.35)
    archive = ROOT / "home" / "Downloads" / (name + ".boltpack")
    before = archive.stat().st_atime_ns
    x("type", "--delay", "40", str(archive))
    sleep(0.8)
    observe(prefix + "selected-pack", chooser[0])
    key("Return")
    sleep(1.8)
    result = observe(prefix + "file-review")
    print(name, "Archive accessed during selection", archive.stat().st_atime_ns > before)
    return result


def schema_findings(output):
    # Return only structured public schema errors. Never include log text,
    # paths, values, environment variables or account data in job output.
    found = set()
    for line in output.lower().splitlines():
        if b"bundle.json" not in line and b"peerstep.boltpack" not in line:
            continue
        for kind, field in re.findall(
                rb"\b(missing|duplicate|unknown) field [`'\"]([a-z][a-z_]{0,39})[`'\"]", line):
            found.add((kind.decode(), field.decode()))
        for a, b in re.findall(rb"at line (\d{1,5}) column (\d{1,5})\b", line):
            found.add(("line-column", (int(a), int(b))))
        for cause in ("missing field", "invalid type", "missing or invalid", "invalid length",
                      "unknown variant", "duplicate field", "invalid value", "expected",
                      "invalid bundle.json", "could not parse", "unexpected end", "not a file",
                      "failed to read", "archive entry", "not present", "manifest missing"):
            if cause.encode() in line:
                found.add(("reason", cause))
    return sorted(found)


def pack_diagnostic(output):
    # Classify only the test app's documented pack-install messages.
    # Never publish log excerpts, arbitrary paths, or data from other events.
    kinds = (b"bundle.json", b"not_a_pack", b"manifest", b"signature", b"missing",
             b"tar", b"gzip", b"decode", b"read-only", b"permission denied",
             b"no such file", b"too large", b"invalid", b"not found", b"refused",
             b"peerstep.boltpack", b"unsupported", b"version", b"schema")
    subjects = (b"user_utils: install pack", b"user_utils: inspect pack", b"peerstep.boltpack",
                b"bundle.json", b"not_a_pack", b"user_utils: preview pack")
    kinds += (b"inspect pack", b"install pack", b"preview pack", b"unpack",
              b"blocked", b"outside", b"canonical", b"denied", b"open", b"extract",
              b"failed", b"validation", b"deserialize", b"wrong", b"json", b"path")
    return sorted({key.decode() for line in output.lower().splitlines()
                   if any(subject in line for subject in subjects) for key in kinds if key in line})


def install():
    state = startup()
    for i in range(4):
        words = text(state[1])
        if "keychain access" in words or "sign in instead" in words:
            raise RuntimeError("Startup blocked. No personal sign-in attempted.")
        geom = dict(re.findall(r"(\w+)=(\d+)", x("getwindowgeometry", "--shell", state[0])))
        target = tour_controls(words, int(geom["WIDTH"]), int(geom["HEIGHT"]))
        if target and window() == state[0]:
            x("mousemove", "--window", state[0], *target, "click", 1)
            sleep(1.2)
            if not window():
                break
            state = observe("dismiss-" + str(i))
            continue
        if not re.search("welcome|getting started|onboarding|quick tour|choose your", words):
            break
        if not click(state, ["skip", "later", "continue", "next"]):
            break
        if not window():
            break
        state = observe("welcome-" + str(i))
    if not window():
        x("key", "ctrl+alt+space")
        sleep(1)
    wid = wait_window(5)
    x("windowactivate", wid)
    state = observe("launcher", wid)
    words = text(state[1])
    if "keychain" in words or "reaching boltex" in words or "sign in" in words:
        raise RuntimeError("Startup panel still open")
    bar_y = next((py for word, px, py in state[1] if 70 < py < 175 and word == "search"), 125)
    state = settings_import()
    # The background toolbar also contains the word Install.
    review = [(v, px, py) for v, px, py in state[1]
              if v == "install" and (px, py) != pack_button(state[1])]
    if not offers_install(text(state[1])) or not click((state[0], review), ["install"]):
        raise RuntimeError("Peerstep installation was not offered")
    sleep(1)
    if not window():
        x("key", "ctrl+alt+space")
        sleep(1)
    state = observe("installed")
    if "peerstep" in text(state[1]):
        if "install anyway" in text(state[1]):
            click(state, ["anyway"])
            state = observe("confirmed")
        click(state, ["done", "close"])
    if not window():
        x("key", "ctrl+alt+space")
        sleep(1)
    # First-run approval, only for the local Peerstep pack.
    launcher = observe("preflight")
    if "search" in text(launcher[1]):
        bar_y = next((py for word, px, py in launcher[1] if word == "search" and py < 160), bar_y)
        x("mousemove", "--window", launcher[0], 220, bar_y, "click", 1)
    query("vite")
    for i in range(4):
        state = observe("approval-" + str(i))
        words = text(state[1])
        if "conflict" in words and "sass" in words:
            return
        if "peerstep" not in words:
            break
        if re.search("approve|accept|permission|review|trust|needs your ok", words):
            if not click(state, ["approve", "accept", "review"]):
                key("Return")
            sleep(1)
        else:
            query("vite")
    raise RuntimeError("Could not confirm the first live result")


def exercise():
    wid, words = observe("baseline")
    if "sass" not in text(words) or "conflict" not in text(words):
        raise RuntimeError("Missing Vite conflict")
    visible_size(wid)
    filename = ROOT / "test.mp4"
    recorder = sp.Popen(["ffmpeg", "-loglevel", "error", "-nostdin", "-f", "x11grab", "-framerate", "20",
                         "-window_id", wid, "-i", os.environ["DISPLAY"], "-an", "-c:v", "libx264",
                         "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv444p", str(filename)])
    try:
        sleep(2)
        query("vite")
        first = text(observe("vite", wid)[1])
        if not ("sass" in first and "conflict" in first and "node" in first):
            raise RuntimeError("Vite pin results missing")
        key("Down", "Down")
        sleep(2)
        observe("detail", wid)
        query("react")
        second = text(observe("react", wid)[1])
        if not ("react" in second and "together" in second and "conflict" in second):
            raise RuntimeError("React mismatch missing")
        key("Down")
        sleep(1.5)
        key("Return")
        sleep(3)
        final = text(observe("paired", wid)[1])
        if "fits" not in final or "together" not in final:
            raise RuntimeError("React trial result missing")
        sleep(2)
    finally:
        recorder.send_signal(signal.SIGINT)
        recorder.wait(timeout=10)
    duration = float(sp.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                      "-of", "csv=p=0", str(filename)]))
    if not 15 <= duration <= 60:
        raise RuntimeError("Outside the required duration")
    filename.rename(OUT / "interaction.mp4")
    print("Two live GUI queries, paired trial and continuous capture passed", duration)


if __name__ == "__main__":
    empty_session_keyring()
    wm = sp.Popen(["openbox", "--config-file", str(ROOT / "wm.xml")],
                  stdout=sp.DEVNULL, stderr=sp.DEVNULL)
    sleep(1)
    started = monotonic()
    with open("app.log", "wb") as log:
        executable = Path(os.environ["PEERSTEP_APP"])
        assert executable.resolve(strict=True) == Path("/usr/bin/bolt") and os.getuid() == 1000
        app = sp.Popen([str(executable)], stdout=log, stderr=log, start_new_session=True)
        try:
            install()
            exercise()
            elapsed = monotonic() - started
            if elapsed >= 120:
                raise RuntimeError("Two-minute target missed")
            print("Launch through trial", round(elapsed, 2), "s")
        finally:
            print("Application exit at end of test:", app.poll())
            # A live process can still have a failed web view. Report categories
            # only. Never publish the application log or environment contents.
            message = Path("app.log").read_bytes()[:150000].lower()
            print("Pack event classes", pack_diagnostic(message))
            print("Pack schema diagnostic", schema_findings(message))
            # This private tmpfs started empty. Limit this check to the
            # documented app troubleshooting log in that disposable directory.
            for log_path in ROOT.rglob("bolt-startup.log"):
                if log_path.resolve().is_relative_to(ROOT) and log_path.is_file():
                    with log_path.open("rb") as stream:
                        events = stream.read(1000000)
                        print("Install event classes", pack_diagnostic(events))
                        print("Install schema diagnostic", schema_findings(events))
            for hint in ["cannot open display", "error while loading shared libraries",
                         "sandbox", "permission denied", "segmentation fault", "not found", "panic",
                         "gbm buffer", "egl", "dmabuf", "webprocess", "networkprocess",
                         "bwrap", "failed to load", "webkit", "schema", "dbus", "gdk-warning"]:
                if hint.encode() in message:
                    print("Startup diagnostic:", hint)
            for line in message.splitlines():
                if b"permission denied" in line:
                    markers = ("apprun", "appimage", "/opt/boltex", "/tmp/", "usr/bin/bolt",
                               "exec", "spawn", "helper", "mount", "open", "create", "mkdir",
                               "sandbox", "webkit", "bubblewrap", "cannot access")
                    print("Permission context", [s for s in markers if s.encode() in line])
                if not re.search(rb"error|failed|not found|critical|cannot|denied|no such file", line):
                    continue
                # Fixed public diagnostics only. Never print paths or arbitrary log data.
                terms = ("webprocess", "networkprocess", "dbus", "sandbox", "bwrap",
                         "permission denied", "no such file", "libegl", "libgl", "swrast",
                         "display", "spawn", "webkit", "gtk", "symbol lookup", "egl",
                         "graphics", "glx", "crash", "failed", "not found", "opengl",
                         "cannot open shared object file", "library", "schema", "settings",
                         "ssl", "tls", "certificate", "fatal", "wayland", "appimage",
                         "resource", "compositing", "render", "connection refused")
                terms += ("database", "postgres", "initdb", "disk", "no space", "timeout",
                          "read-only", "read only", "refused", "backend", "unavailable",
                          "keychain", "keyring", "connect", "service", "user", "splash",
                          "starting", "startup", "session", "server", "network", "local")
                terms += ("filechooser", "file chooser", "dialog", "portal",
                          "icon", "pixbuf", "mime", "gdk", "theme", "module",
                          "dconf", "bus", "directory", "assertion", "load",
                          "gtk_widget", "gtk_file", "critical", "warning")
                tags = [term for term in terms if term.encode() in line]
                if len(tags) >= 2:
                    print("Diagnostic categories:", ", ".join(tags))
            if app.poll() is None:
                os.killpg(app.pid, signal.SIGTERM)
            wm.terminate()
