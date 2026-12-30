import os
import platform
import subprocess
import json
import shutil
from pathlib import Path

try:
    import psutil
except Exception:
    psutil = None


def get_pc_specs():
    info = {
        "os": platform.platform(),
        "os_version": platform.version(),
        "machine": platform.machine(),
        "processor": platform.processor(),
        "python": platform.python_version(),
        "hostname": platform.node(),
    }
    if psutil:
        vm = psutil.virtual_memory()
        info.update({
            "cpu_cores_physical": psutil.cpu_count(logical=False),
            "cpu_cores_logical": psutil.cpu_count(logical=True),
            "cpu_percent": psutil.cpu_percent(interval=0.4),
            "ram_total_gb": round(vm.total / (1024**3), 2),
            "ram_used_gb": round(vm.used / (1024**3), 2),
            "ram_available_gb": round(vm.available / (1024**3), 2),
            "ram_percent": vm.percent,
        })
        try:
            disks = []
            for p in psutil.disk_partitions(all=False):
                try:
                    u = psutil.disk_usage(p.mountpoint)
                    disks.append({
                        "device": p.device,
                        "mount": p.mountpoint,
                        "total_gb": round(u.total / (1024**3), 2),
                        "used_gb": round(u.used / (1024**3), 2),
                        "free_gb": round(u.free / (1024**3), 2),
                        "percent": u.percent,
                    })
                except Exception:
                    continue
            info["disks"] = disks
        except Exception:
            pass
    return info


# Allowlisted apps/settings for safety
APP_COMMANDS = {
    "notepad": ["notepad.exe"],
    "calculator": ["calc.exe"],
    "paint": ["mspaint.exe"],
    "explorer": ["explorer.exe"],
    "file explorer": ["explorer.exe"],
    "cmd": ["cmd.exe"],
    "command prompt": ["cmd.exe"],
    "powershell": ["powershell.exe"],
    "task manager": ["taskmgr.exe"],
    "control panel": ["control.exe"],
    "settings": ["cmd.exe", "/c", "start", "ms-settings:"],
    "edge": ["cmd.exe", "/c", "start", "msedge"],
    "chrome": ["cmd.exe", "/c", "start", "chrome"],
    "snipping tool": ["snippingtool.exe"],
}

SETTINGS_URIS = {
    "wifi": "ms-settings:network-wifi",
    "network": "ms-settings:network-status",
    "bluetooth": "ms-settings:bluetooth",
    "display": "ms-settings:display",
    "sound": "ms-settings:sound",
    "notifications": "ms-settings:notifications",
    "apps": "ms-settings:appsfeatures",
    "storage": "ms-settings:storagesense",
    "windows update": "ms-settings:windowsupdate",
    "update": "ms-settings:windowsupdate",
    "privacy": "ms-settings:privacy",
    "about": "ms-settings:about",
    "personalization": "ms-settings:personalization",
}


def open_app(name: str):
    name = (name or "").strip().lower()
    # direct match or partial
    cmd = APP_COMMANDS.get(name)
    if not cmd:
        for k, v in APP_COMMANDS.items():
            if name == k or name in k or k in name:
                cmd = v
                name = k
                break
    if not cmd:
        return {"ok": False, "error": f"App '{name}' is not in the safe allowlist. Try: {', '.join(sorted(set(APP_COMMANDS.keys())))}"}
    try:
        subprocess.Popen(cmd, shell=False)
        return {"ok": True, "message": f"Opened {name}."}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def open_setting(name: str):
    name = (name or "").strip().lower()
    uri = SETTINGS_URIS.get(name)
    if not uri:
        for k, v in SETTINGS_URIS.items():
            if name in k or k in name:
                uri = v
                name = k
                break
    if not uri:
        return {"ok": False, "error": f"Setting '{name}' not recognized. Try: {', '.join(sorted(SETTINGS_URIS.keys()))}"}
    try:
        subprocess.Popen(["cmd.exe", "/c", "start", uri], shell=False)
        return {"ok": True, "message": f"Opened Windows setting: {name}."}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def search_files(query: str, root: str = None, limit: int = 25):
    """Search common user locations for filenames containing query. Safe/read-only."""
    query = (query or "").strip()
    if not query or len(query) < 2:
        return {"ok": False, "error": "Please provide a search query (2+ characters)."}
    home = Path.home()
    roots = []
    if root:
        roots = [Path(root)]
    else:
        for name in ["Desktop", "Documents", "Downloads", "Pictures", "Videos"]:
            p = home / name
            if p.exists():
                roots.append(p)
    results = []
    ql = query.lower()
    for base in roots:
        try:
            for p in base.rglob("*"):
                try:
                    name = p.name.lower()
                except Exception:
                    continue
                if ql in name:
                    results.append({
                        "name": p.name,
                        "path": str(p),
                        "is_dir": p.is_dir(),
                    })
                    if len(results) >= limit:
                        return {"ok": True, "results": results, "truncated": True, "roots": [str(r) for r in roots]}
        except Exception:
            continue
    return {"ok": True, "results": results, "truncated": False, "roots": [str(r) for r in roots]}


def open_path(path: str):
    """Open a file/folder in Explorer. Only allows paths under user home for safety."""
    if not path:
        return {"ok": False, "error": "No path provided."}
    p = Path(path).expanduser().resolve()
    home = Path.home().resolve()
    # allow within home or Desktop project area
    allowed_roots = [home]
    try:
        desktop = Path(os.path.join(os.environ.get('USERPROFILE', str(home)), 'Desktop')).resolve()
        allowed_roots.append(desktop)
    except Exception:
        pass
    if not any(str(p).lower().startswith(str(r).lower()) for r in allowed_roots):
        return {"ok": False, "error": "For safety, Fusync AI can only open files inside your user folder."}
    if not p.exists():
        return {"ok": False, "error": "Path does not exist."}
    try:
        if p.is_dir():
            subprocess.Popen(["explorer.exe", str(p)])
        else:
            os.startfile(str(p))  # Windows
        return {"ok": True, "message": f"Opened: {p}"}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def parse_local_intent(text: str):
    """Very small rule-based intent parser for safe PC actions.
    Returns dict {action, args, confidence, reply} or None.
    """
    t = (text or "").strip().lower()
    if not t:
        return None

    # PC specs
    spec_triggers = ["pc spec", "pc specs", "system spec", "system specs", "my specs", "cpu", "ram", "memory", "disk space", "storage", "computer spec", "device spec", "how much ram", "how much memory"]
    if any(k in t for k in spec_triggers) and any(k in t for k in ["what", "show", "check", "how much", "my", "pc", "system", "spec", "ram", "cpu", "storage", "disk"]):
        return {"action": "pc_specs", "args": {}, "confidence": 0.9}

    # open app
    for prefix in ["open ", "launch ", "start "]:
        if t.startswith(prefix):
            target = t[len(prefix):].strip().strip('.')
            # avoid opening urls/files generically
            if target.startswith("http") or "\\" in target or "/" in target:
                return None
            # settings phrasing
            if target.startswith("settings") or target.endswith("settings"):
                # e.g. "open bluetooth settings"
                for k in SETTINGS_URIS:
                    if k in target:
                        return {"action": "open_setting", "args": {"name": k}, "confidence": 0.9}
                return {"action": "open_setting", "args": {"name": "about"}, "confidence": 0.6}
            if target in APP_COMMANDS or any(target in k or k in target for k in APP_COMMANDS):
                return {"action": "open_app", "args": {"name": target}, "confidence": 0.9}
            # check settings keywords
            for k in SETTINGS_URIS:
                if target == k or f"{k} settings" == target:
                    return {"action": "open_setting", "args": {"name": k}, "confidence": 0.9}

    # toggle/open settings
    if "setting" in t or "settings" in t:
        for k in SETTINGS_URIS:
            if k in t:
                return {"action": "open_setting", "args": {"name": k}, "confidence": 0.85}

    # search files
    for prefix in ["search for ", "find file ", "find files ", "search files for ", "look for file ", "look for "]:
        if t.startswith(prefix):
            q = text.strip()[len(prefix):].strip().strip('"')
            return {"action": "search_files", "args": {"query": q}, "confidence": 0.9}
    if t.startswith("find ") and ("file" in t or "." in t):
        q = text.strip()[5:].strip()
        q = q.replace("file named", "").replace("files named", "").replace("file", "").strip()
        if q:
            return {"action": "search_files", "args": {"query": q}, "confidence": 0.75}

    return None


def execute_intent(intent: dict):
    action = intent.get("action")
    args = intent.get("args", {})
    if action == "pc_specs":
        return {"ok": True, "action": action, "result": get_pc_specs()}
    if action == "open_app":
        return {**open_app(args.get("name", "")), "action": action}
    if action == "open_setting":
        return {**open_setting(args.get("name", "")), "action": action}
    if action == "search_files":
        return {**search_files(args.get("query", ""), args.get("root")), "action": action}
    if action == "open_path":
        return {**open_path(args.get("path", "")), "action": action}
    return {"ok": False, "error": f"Unknown action: {action}"}
