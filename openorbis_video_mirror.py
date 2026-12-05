#!/usr/bin/env python3
# OpenOrbis-OS universal display manager (runs as a systemd service inside X).
# - Enables every connected output (HDMI / DP / eDP / DVI / VGA / VirtualBox).
# - Wires PRIME secondary GPUs so their ports (often HDMI) show up.
# - Mirrors all outputs on one common mode (<=1080p); if none is shared, scales
#   each output from its own preferred mode to the primary's size.
import os
import re
import subprocess
import sys
import time

CAP_AREA = 1920 * 1080
os.environ.setdefault("DISPLAY", ":0")
os.environ.setdefault("XAUTHORITY", os.path.join(os.environ.get("HOME", "/home/openps4"), ".Xauthority"))

_last = None
_wired_providers = set()


def log_once(msg):
    global _last
    if msg != _last:
        _last = msg
        try:
            subprocess.run(["logger", "-t", "openorbis-video-mirror", "--", msg], timeout=5)
        except Exception:
            pass
        print(msg, flush=True)


def run(args, timeout=20):
    return subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          universal_newlines=True, timeout=timeout)


def parse(query):
    outs, order, cur = {}, [], None
    for line in query.splitlines():
        m = re.match(r"^(\S+) (connected|disconnected)(.*)$", line)
        if m:
            name, state, rest = m.groups()
            cur = name
            order.append(name)
            gm = re.search(r"\b(\d+x\d+)([+-]\d+[+-]\d+)\b", rest)
            outs[name] = {
                "connected": state == "connected",
                "primary": " primary" in (" " + rest),
                "geom": gm is not None,
                "pos": gm.group(2) if gm else None,
                "modes": [],
                "pref": None,
            }
            continue
        m = re.match(r"^\s+(\d+x\d+)(\S*)\s+(.*)$", line)
        if m and cur:
            mode, suffix, rates = m.groups()
            if suffix:  # interlaced / odd variants: skip
                continue
            if mode not in outs[cur]["modes"]:
                outs[cur]["modes"].append(mode)
            if "+" in rates and outs[cur]["pref"] is None:
                outs[cur]["pref"] = mode
    return outs, order


def area(mode):
    w, h = mode.split("x")
    return int(w) * int(h)


def needs_reapply(outs, order):
    conn = [n for n in order if outs[n]["connected"]]
    if not conn:
        return False
    if any(not outs[n]["geom"] for n in conn):
        return True
    if len(conn) > 1 and any(outs[n].get("pos") != "+0+0" for n in conn):
        return True
    return False


def pick_capped(o):
    modes = o["modes"]
    pref = o["pref"]
    if pref and area(pref) <= 1920 * 1200:
        return pref
    capped = [m for m in modes if area(m) <= CAP_AREA]
    if capped:
        return max(capped, key=area)
    return pref or (modes[0] if modes else None)


def plan(outs, order):
    """Return a list of candidate xrandr argument lists (first that works wins)."""
    conn = [n for n in order if outs[n]["connected"]]
    if not conn:
        return []
    primary = next((n for n in conn if outs[n]["primary"]), conn[0])
    if len(conn) == 1:
        o = outs[primary]
        if o["geom"] and (o["primary"] or primary == "default"):
            return []
        candidates = []
        best = pick_capped(o)
        if best:
            candidates.append(["--output", primary, "--mode", best, "--pos", "0x0", "--primary"])
        if "1280x720" in o["modes"] and best != "1280x720":
            candidates.append(["--output", primary, "--mode", "1280x720", "--pos", "0x0", "--primary"])
        candidates.append(["--output", primary, "--auto", "--primary", "--pos", "0x0"])
        return candidates

    candidates = []
    common = set(outs[conn[0]]["modes"])
    for n in conn[1:]:
        common &= set(outs[n]["modes"])
    if common:
        capped = [m for m in common if area(m) <= CAP_AREA]
        mode = max(capped or common, key=area)
        for chosen in [mode] + [m for m in ("1280x720", "1024x768") if m in common and m != mode]:
            args = []
            for n in conn:
                if n == primary:
                    args += ["--output", n, "--mode", chosen, "--pos", "0x0", "--primary"]
                else:
                    args += ["--output", n, "--mode", chosen, "--pos", "0x0", "--same-as", primary]
            candidates.append(args)

    target = pick_capped(outs[primary])
    if target:
        args = ["--output", primary, "--mode", target, "--pos", "0x0", "--primary"]
        for n in conn:
            if n == primary:
                continue
            own = pick_capped(outs[n])
            if own:
                args += ["--output", n, "--mode", own, "--pos", "0x0", "--scale-from", target]
            else:
                args += ["--output", n, "--auto", "--pos", "0x0"]
        candidates.append(args)

    # Mirror-at-origin fallback when --scale-from is rejected (e.g. legacy GPU / PRIME)
    origin_auto = []
    for n in conn:
        if n == primary:
            origin_auto += ["--output", n, "--auto", "--pos", "0x0", "--primary"]
        else:
            origin_auto += ["--output", n, "--auto", "--pos", "0x0"]
    candidates.append(origin_auto)

    # last resort: just switch everything on
    last = []
    for n in conn:
        last += ["--output", n, "--auto"]
    candidates.append(last)
    return candidates


def setup_prime():
    try:
        text = run(["xrandr", "--listproviders"]).stdout
    except Exception:
        return
    for block in re.split(r"(?m)^(?=Provider \d+:)", text):
        m = re.match(r"Provider (\d+):", block)
        if m and m.group(1) != "0" and "Sink Output" in block:
            pid = m.group(1)
            if pid not in _wired_providers:
                r = run(["xrandr", "--setprovideroutputsource", pid, "0"])
                if r.returncode == 0:
                    _wired_providers.add(pid)


def main():
    last_sig = None
    power_done = False
    while True:
        try:
            q = run(["xrandr", "--query"])
        except Exception:
            log_once("xrandr is unavailable; will retry")
            _wired_providers.clear()
            time.sleep(5)
            continue
        if q.returncode != 0:
            log_once("X display is not ready; waiting for " + os.environ["DISPLAY"])
            _wired_providers.clear()
            power_done = False
            time.sleep(3)
            continue
        if not power_done:
            for cmd in (["xset", "s", "off"], ["xset", "-dpms"], ["xset", "s", "noblank"]):
                try:
                    run(cmd, 5)
                except Exception:
                    pass
            power_done = True
        setup_prime()
        outs, order = parse(run(["xrandr", "--query"]).stdout)
        conn = [n for n in order if outs[n]["connected"]]
        sig = tuple(conn)
        if conn and (sig != last_sig or needs_reapply(outs, order)):
            applied = False
            for args in plan(outs, order):
                r = run(["xrandr"] + args)
                if r.returncode == 0:
                    log_once("Applied display layout: " + " ".join(args))
                    applied = True
                    break
            if not applied and plan(outs, order):
                log_once("No xrandr layout could be applied; will retry")
            last_sig = sig
        elif not conn:
            log_once("Waiting for a connected display output")
            last_sig = None
        time.sleep(3)


if __name__ == "__main__":
    main()
