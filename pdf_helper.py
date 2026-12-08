import asyncio
import base64
import csv
import ctypes
from ctypes import wintypes
import json
import math
import os
import re
import socket
import sys
import threading
import tkinter as tk
import urllib.request
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from tkinter import filedialog
from urllib.parse import parse_qs, urlparse
from playwright.async_api import async_playwright

if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

HOST = "127.0.0.1"
HELPER_PORTS = [8787, 18787, 28787, 38787]
ACTIVE_PORT = HELPER_PORTS[0]
APP_WEB_URL = "https://manit-ch.github.io/saraburi-transport/"

JOBS = {}
JOBS_LOCK = threading.Lock()
UI_APP = None


def resource_path(rel_path: str) -> str:
    base_dir = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base_dir, rel_path)


def focus_existing_browser_window(title_keyword: str = "โปรแกรมช่วยเปิดระยะทางขนส่งวัสดุก่อสร้าง") -> bool:
    """Bring an existing browser window with the app tab active to the foreground."""
    if os.name != "nt":
        return False
    try:
        user32 = ctypes.windll.user32
        matched_hwnds = []

        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def _enum_cb(hwnd, _lparam):
            if user32.IsWindowVisible(hwnd):
                length = user32.GetWindowTextLengthW(hwnd)
                if length > 0:
                    buf = ctypes.create_unicode_buffer(length + 1)
                    user32.GetWindowTextW(hwnd, buf, length + 1)
                    if title_keyword in buf.value:
                        matched_hwnds.append(hwnd)
            return True

        user32.EnumWindows(_enum_cb, 0)
        if not matched_hwnds:
            return False

        hwnd = matched_hwnds[0]
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return False


def open_or_focus_web_app():
    if not focus_existing_browser_window():
        webbrowser.open(APP_WEB_URL)


def sanitize_filename(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|]+', "_", name).strip()


def pick_output_folder() -> str:
    if UI_APP is not None and UI_APP.root is not None:
        done_evt = threading.Event()
        result = {"folder": ""}

        def _ask():
            try:
                UI_APP.root.attributes("-topmost", True)
                folder = filedialog.askdirectory(
                    parent=UI_APP.root,
                    title="เลือกโฟลเดอร์สำหรับบันทึกไฟล์ PDF และ Excel สรุประยะทาง",
                )
                result["folder"] = folder or ""
            finally:
                UI_APP.root.attributes("-topmost", False)
                done_evt.set()

        UI_APP.root.after(0, _ask)
        done_evt.wait()
        return result["folder"]

    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    folder = filedialog.askdirectory(title="เลือกโฟลเดอร์สำหรับบันทึกไฟล์ PDF และ Excel สรุประยะทาง")
    root.destroy()
    return folder or ""


def format_coords6(coord_str: str) -> str:
    parts = [p.strip() for p in str(coord_str).split(",")]
    if len(parts) != 2:
        return coord_str
    try:
        return f"{float(parts[0]):.6f}, {float(parts[1]):.6f}"
    except ValueError:
        return coord_str


async def extract_routes_from_page(page) -> list[dict]:
    """Extract all displayed route distances (km) directly from Google Maps DOM."""
    raw_trips = await page.evaluate("""() => {
        const seen = new Set();
        const out = [];
        for (const el of document.querySelectorAll('[data-trip-index]')) {
            const idx = el.getAttribute('data-trip-index');
            if (idx === null || seen.has(idx)) continue;
            const txt = (el.innerText || '').replace(/\\s+/g, ' ').trim();
            if (/(\\d+(?:\\.\\d+)?)\\s*(?:กม\\.|km|ม\\.|m\\b)/.test(txt)) {
                seen.add(idx);
                out.push({ idx: parseInt(idx, 10), text: txt });
            }
        }
        return out.sort((a, b) => a.idx - b.idx);
    }""")

    routes = []
    for item in raw_trips:
        txt = item.get("text", "")
        km_val = None
        km_match = re.search(r'(\d+(?:,\d+)*(?:\.\d+)?)\s*(?:กม\.|km)', txt)
        if km_match:
            km_val = float(km_match.group(1).replace(",", ""))
        else:
            m_match = re.search(r'(\d+(?:,\d+)*(?:\.\d+)?)\s*(?:ม\.|m\b)', txt)
            if m_match:
                km_val = float(m_match.group(1).replace(",", "")) / 1000.0
        if km_val is not None:
            routes.append({
                "index": len(routes) + 1,
                "distanceKm": round(km_val, 2),
                "text": txt,
            })
    return routes


def write_summary_csv(csv_path: str, dest_display: str, summary_rows: list[dict]):
    max_routes = max([len(r["routes"]) for r in summary_rows] + [1])
    header = (
        ["ลำดับ", "จุดเริ่มต้น / แหล่งวัสดุ"]
        + [f"Route {i + 1} (กม.)" for i in range(max_routes)]
        + ["ระยะทางที่สั้นที่สุด (กม.)"]
    )
    gravel_vals = [
        r["shortestFlooredKm"]
        for r in summary_rows
        if r.get("id") in (1, 2) and r.get("shortestFlooredKm") is not None
    ]
    gravel_min = min(gravel_vals) if gravel_vals else None

    with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["พิกัดปลายทาง", dest_display])
        writer.writerow(header)
        for row in summary_rows:
            route_cols = []
            for i in range(max_routes):
                if i < len(row["routes"]):
                    route_cols.append(f"{row['routes'][i]['distanceKm']:.2f}")
                else:
                    route_cols.append("")
            row_id = row.get("id")
            if row_id == 1:
                shortest_str = ""
            elif row_id == 2:
                shortest_str = str(gravel_min) if gravel_min is not None else "-"
            else:
                shortest_str = str(row["shortestFlooredKm"]) if row["shortestFlooredKm"] is not None else "-"
            writer.writerow([row["id"], row["name"], *route_cols, shortest_str])


def build_a4_html(pages_data: list[dict], dest_display: str) -> str:
    blocks = []
    for idx, item in enumerate(pages_data):
        break_css = "page-break-after: always;" if idx < len(pages_data) - 1 else ""
        blocks.append(f"""
            <div class="page" style="{break_css}">
                <div class="hdr">
                    <span>#{item['id']:02d} {item['name']}</span>
                    <span>ปลายทาง: {dest_display}</span>
                </div>
                <img src="data:image/png;base64,{item['b64']}" />
            </div>
        """)
    return f"""<!DOCTYPE html>
<html>
<head>
<meta charset="UTF-8">
<style>
    @page {{ size: A4 landscape; margin: 6mm; }}
    html, body {{ margin: 0; padding: 0; background: #fff; font-family: 'Segoe UI', Tahoma, sans-serif; }}
    .page {{ width: 100%; height: 196mm; display: flex; flex-direction: column; box-sizing: border-box; }}
    .hdr {{ font-size: 12px; color: #0f172a; padding-bottom: 4px; display: flex; justify-content: space-between; font-weight: 700; }}
    img {{ width: 100%; height: calc(100% - 22px); object-fit: contain; border: 1px solid #cbd5e1; }}
</style>
</head>
<body>
    {''.join(blocks)}
</body>
</html>"""


def update_job(job_id: str, **kwargs):
    with JOBS_LOCK:
        if job_id in JOBS:
            JOBS[job_id].update(kwargs)
            snapshot = dict(JOBS[job_id])
        else:
            snapshot = None

    if UI_APP is not None and snapshot is not None:
        status = snapshot.get("status")
        phase = snapshot.get("phase")
        if status == "done":
            UI_APP.set_status("สร้างไฟล์ PDF & Excel สำเร็จ! พร้อมรับคำสั่งถัดไป", "#34d399")
        elif status == "error":
            UI_APP.set_status("เกิดข้อผิดพลาดระหว่างสร้างไฟล์ (พร้อมรับคำสั่งใหม่)", "#fb7185")
        elif phase == "merging":
            UI_APP.set_status("กำลังรวมไฟล์ PDF 10 หน้า และสร้าง Excel (.csv)...", "#38bdf8")
        elif snapshot.get("currentIndex"):
            UI_APP.set_status(
                f"กำลังสร้าง PDF: จุดที่ {snapshot['currentIndex']}/{snapshot.get('total', 10)} ({snapshot.get('percent', 0)}%)",
                "#38bdf8",
            )


async def _preload_and_wait_tab(context, loc: dict, dest_clean: str, idx: int, total: int):
    loc_id = int(loc["id"])
    loc_name = str(loc["name"])
    lat = loc["lat"]
    lng = loc["lng"]
    url = f"https://www.google.com/maps/dir/?api=1&origin={lat},{lng}&destination={dest_clean}&travelmode=driving&hl=th"
    print(f"  -> [{idx + 1}/{total}] Preloading #{loc_id:02d} {loc_name}...")
    tab = await context.new_page()
    await tab.goto(url, wait_until="domcontentloaded", timeout=30000)
    try:
        await tab.wait_for_function(
            "() => document.querySelectorAll('[data-trip-index]').length > 0 && /กม\\.|km|นาที|min/.test(document.body.innerText)",
            timeout=15000,
        )
    except Exception:
        pass
    return idx, loc_id, loc_name, tab


async def _wait_for_route_canvas_ready(tab):
    """Ensure map canvas, map controls, and route polylines finish painting after tab activation."""
    try:
        await tab.wait_for_function(
            """() => {
                const canvas = document.querySelector('canvas');
                const zoom = document.querySelector('button[aria-label*="ซูมเข้า"], button[aria-label*="Zoom in"]');
                const trip = document.querySelector('[data-trip-index]');
                return !!(canvas && canvas.width > 0 && zoom && trip);
            }""",
            timeout=10000,
        )
    except Exception:
        pass
    try:
        await tab.wait_for_load_state("networkidle", timeout=4000)
    except Exception:
        pass
    try:
        await tab.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
    except Exception:
        pass
    await tab.wait_for_timeout(1200)


async def _run_pdf_job_async(job_id: str, destination: str, locations: list[dict], output_dir: str):
    dest_clean = destination.replace(" ", "")
    dest_display = format_coords6(destination)
    dest_slug = dest_display.replace(", ", "_")
    total = len(locations)
    pages_data = []
    summary_rows = []

    launch_args = [
        "--disable-background-timer-throttling",
        "--disable-renderer-backgrounding",
        "--disable-backgrounding-occluded-windows",
    ]
    async with async_playwright() as p:
        try:
            browser = await p.chromium.launch(headless=True, channel="msedge", args=launch_args)
        except Exception:
            browser = await p.chromium.launch(headless=True, args=launch_args)

        context = await browser.new_context(
            viewport={"width": 1414, "height": 1000},
            device_scale_factor=2,
            locale="th-TH",
        )
        pdf_page = await context.new_page()

        batch_size = 5
        for batch_start in range(0, total, batch_size):
            batch_locs = locations[batch_start:batch_start + batch_size]

            update_job(
                job_id,
                currentIndex=batch_start + 1,
                currentName=f"กำลังโหลดล่วงหน้า {len(batch_locs)} เส้นทาง...",
                phase="capturing",
                percent=int((batch_start / total) * 90),
            )

            # Step 1: Open, navigate, and wait for route text across all tabs in parallel
            batch_tabs = await asyncio.gather(*[
                _preload_and_wait_tab(context, loc, dest_clean, batch_start + offset, total)
                for offset, loc in enumerate(batch_locs)
            ])

            # Step 2: Bring each ready tab to front, extract distances, and capture screenshot
            for idx, loc_id, loc_name, tab in batch_tabs:
                update_job(
                    job_id,
                    currentIndex=idx + 1,
                    currentName=loc_name,
                    phase="capturing",
                )
                try:
                    await tab.bring_to_front()
                    await tab.mouse.move(1200, 120)
                    await _wait_for_route_canvas_ready(tab)

                    routes = await extract_routes_from_page(tab)
                    if not routes:
                        await tab.wait_for_timeout(1600)
                        routes = await extract_routes_from_page(tab)

                    shortest_floored = (
                        math.floor(min(r["distanceKm"] for r in routes))
                        if routes
                        else None
                    )
                    summary_rows.append({
                        "id": loc_id,
                        "name": loc_name,
                        "routes": routes,
                        "shortestFlooredKm": shortest_floored,
                    })

                    png_bytes = await tab.screenshot(type="png")
                    b64 = base64.b64encode(png_bytes).decode("ascii")
                    pages_data.append({"id": loc_id, "name": loc_name, "b64": b64})
                finally:
                    await tab.close()

                update_job(
                    job_id,
                    completed=idx + 1,
                    percent=int(((idx + 1) / total) * 90),
                )

        update_job(job_id, phase="merging", currentName="กำลังรวมไฟล์ PDF และสร้างตาราง Excel...", percent=95)

        merged_name = sanitize_filename(f"รวมเส้นทางทั้งหมด_{total}_จุด_{dest_slug}.pdf")
        merged_path = os.path.join(output_dir, merged_name)
        await pdf_page.set_content(build_a4_html(pages_data, dest_display))
        await pdf_page.pdf(path=merged_path, format="A4", landscape=True, print_background=True)

        csv_name = sanitize_filename(f"สรุประยะทางจาก_PDF_{total}_จุด_{dest_slug}.csv")
        csv_path = os.path.join(output_dir, csv_name)
        write_summary_csv(csv_path, dest_display, summary_rows)

        await browser.close()

    return merged_name, merged_path, csv_name, csv_path, dest_display, summary_rows


def run_pdf_job(job_id: str, destination: str, locations: list[dict], output_dir: str):
    try:
        merged_name, merged_path, csv_name, csv_path, dest_display, summary_rows = asyncio.run(
            _run_pdf_job_async(job_id, destination, locations, output_dir)
        )

        print(f"[PDF Helper] Done! PDF: {merged_path}, CSV: {csv_path}")
        update_job(
            job_id,
            status="done",
            phase="done",
            percent=100,
            mergedFile=merged_name,
            csvFile=csv_name,
            outputDir=output_dir,
            destDisplay=dest_display,
            summaryRows=summary_rows,
        )
    except Exception as exc:
        print(f"[PDF Helper] Error: {exc}", file=sys.stderr)
        update_job(job_id, status="error", phase="error", error=str(exc))


class HelperHandler(BaseHTTPRequestHandler):
    def _send_json(self, status_code: int, payload: dict):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Private-Network", "true")
        self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/health":
            self._send_json(200, {"ok": True, "service": "transport-pdf-helper", "version": "2.9", "port": ACTIVE_PORT})
            return

        if parsed.path == "/job-status":
            qs = parse_qs(parsed.query)
            job_id = (qs.get("id") or [""])[0]
            with JOBS_LOCK:
                job = JOBS.get(job_id)
                snapshot = dict(job) if job else None
            if not snapshot:
                self._send_json(404, {"ok": False, "error": "ไม่พบงานพิมพ์ PDF"})
                return
            self._send_json(200, {"ok": True, **snapshot})
            return

        self._send_json(404, {"ok": False, "error": "Not found"})

    def do_POST(self):
        parsed = urlparse(self.path)
        if parsed.path == "/focus":
            if UI_APP is not None:
                UI_APP.focus()
            self._send_json(200, {"ok": True})
            return

        if parsed.path == "/open-folder":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length).decode("utf-8")
                data = json.loads(raw or "{}")
                folder = str(data.get("outputDir", "")).strip()
                if not folder or not os.path.isdir(folder):
                    self._send_json(400, {"ok": False, "error": "ไม่พบโฟลเดอร์ที่ระบุ"})
                    return
                if hasattr(os, "startfile"):
                    os.startfile(os.path.abspath(folder))
                self._send_json(200, {"ok": True})
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": str(exc)})
            return

        if parsed.path != "/start-pdf-job":
            self._send_json(404, {"ok": False, "error": "Not found"})
            return

        try:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8")
            data = json.loads(raw or "{}")

            destination = str(data.get("destination", "")).strip()
            locations = data.get("locations", [])
            output_dir = str(data.get("outputDir", "")).strip()

            if not destination or not isinstance(locations, list) or len(locations) == 0:
                self._send_json(400, {"ok": False, "error": "ข้อมูลพิกัดปลายทางหรือรายการจุดไม่ถูกต้อง"})
                return

            if not output_dir:
                output_dir = pick_output_folder()
                if not output_dir:
                    self._send_json(200, {"ok": False, "cancelled": True})
                    return

            os.makedirs(output_dir, exist_ok=True)
            job_id = uuid.uuid4().hex[:12]
            with JOBS_LOCK:
                JOBS[job_id] = {
                    "jobId": job_id,
                    "status": "running",
                    "phase": "starting",
                    "completed": 0,
                    "currentIndex": 0,
                    "total": len(locations),
                    "percent": 0,
                    "currentName": "กำลังเตรียมเบราว์เซอร์...",
                    "outputDir": output_dir,
                    "mergedFile": "",
                    "csvFile": "",
                    "error": "",
                }

            print(f"[PDF Helper] Job {job_id}: Printing {len(locations)} routes to {output_dir}")
            t = threading.Thread(target=run_pdf_job, args=(job_id, destination, locations, output_dir), daemon=True)
            t.start()

            self._send_json(200, {"ok": True, "jobId": job_id, "total": len(locations), "outputDir": output_dir})
        except Exception as exc:
            print(f"[PDF Helper] Error: {exc}", file=sys.stderr)
            self._send_json(500, {"ok": False, "error": str(exc)})

    def log_message(self, format, *args):
        pass


def find_existing_helper_port() -> int | None:
    """Return port if another instance of transport-pdf-helper is already running."""
    for port in HELPER_PORTS:
        try:
            with urllib.request.urlopen(f"http://{HOST}:{port}/health", timeout=0.35) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                if data.get("ok") and data.get("service") == "transport-pdf-helper":
                    return port
        except Exception:
            continue
    return None


class Win32TrayIcon:
    """Lightweight native Windows System Tray icon using ctypes (zero external dependencies)."""

    WM_TRAYICON = 0x0400 + 20  # WM_USER + 20
    WM_DESTROY = 0x0002
    WM_LBUTTONUP = 0x0202
    WM_LBUTTONDBLCLK = 0x0203
    WM_RBUTTONUP = 0x0205
    NIM_ADD = 0x00000000
    NIM_DELETE = 0x00000002
    NIF_MESSAGE = 0x00000001
    NIF_ICON = 0x00000002
    NIF_TIP = 0x00000004
    IMAGE_ICON = 1
    LR_LOADFROMFILE = 0x00000010
    LR_DEFAULTSIZE = 0x00000040
    MF_STRING = 0x00000000
    MF_SEPARATOR = 0x00000800
    TPM_LEFTALIGN = 0x0000
    TPM_BOTTOMALIGN = 0x0020
    TPM_RETURNCMD = 0x0100

    def __init__(self, ico_path: str, tooltip: str, on_show, on_open_web, on_exit):
        self.ico_path = ico_path
        self.tooltip = tooltip[:127]
        self.on_show = on_show
        self.on_open_web = on_open_web
        self.on_exit = on_exit
        self.hwnd = None
        self.hicon = None
        self._thread = None
        self._nid = None
        self._wndproc_ref = None

    def start(self):
        if os.name != "nt":
            return
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

    def stop(self):
        if os.name != "nt" or not self.hwnd:
            return
        try:
            user32 = ctypes.windll.user32
            user32.PostMessageW(self.hwnd, self.WM_DESTROY, 0, 0)
        except Exception:
            pass

    def _run_loop(self):
        try:
            user32 = ctypes.windll.user32
            shell32 = ctypes.windll.shell32
            kernel32 = ctypes.windll.kernel32

            LRESULT = ctypes.c_ssize_t
            WPARAM = ctypes.c_size_t
            LPARAM = ctypes.c_ssize_t
            WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, WPARAM, LPARAM)

            user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, WPARAM, LPARAM]
            user32.DefWindowProcW.restype = LRESULT

            class WNDCLASSW(ctypes.Structure):
                _fields_ = [
                    ("style", wintypes.UINT),
                    ("lpfnWndProc", WNDPROC),
                    ("cbClsExtra", ctypes.c_int),
                    ("cbWndExtra", ctypes.c_int),
                    ("hInstance", wintypes.HINSTANCE),
                    ("hIcon", wintypes.HICON),
                    ("hCursor", wintypes.HANDLE),
                    ("hbrBackground", wintypes.HBRUSH),
                    ("lpszMenuName", wintypes.LPCWSTR),
                    ("lpszClassName", wintypes.LPCWSTR),
                ]

            class NOTIFYICONDATAW(ctypes.Structure):
                _fields_ = [
                    ("cbSize", wintypes.DWORD),
                    ("hWnd", wintypes.HWND),
                    ("uID", wintypes.UINT),
                    ("uFlags", wintypes.UINT),
                    ("uCallbackMessage", wintypes.UINT),
                    ("hIcon", wintypes.HICON),
                    ("szTip", wintypes.WCHAR * 128),
                ]

            def wnd_proc(hwnd, msg, wparam, lparam):
                if msg == self.WM_TRAYICON:
                    if lparam in (self.WM_LBUTTONUP, self.WM_LBUTTONDBLCLK):
                        self.on_show()
                    elif lparam == self.WM_RBUTTONUP:
                        self._show_menu(user32, hwnd)
                    return 0
                if msg == self.WM_DESTROY:
                    if self._nid is not None:
                        shell32.Shell_NotifyIconW(self.NIM_DELETE, ctypes.byref(self._nid))
                        self._nid = None
                    user32.PostQuitMessage(0)
                    return 0
                return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

            self._wndproc_ref = WNDPROC(wnd_proc)
            hinst = kernel32.GetModuleHandleW(None)
            cls_name = f"TransportPDFHelperTray_{os.getpid()}"

            wc = WNDCLASSW()
            wc.lpfnWndProc = self._wndproc_ref
            wc.hInstance = hinst
            wc.lpszClassName = cls_name
            user32.RegisterClassW(ctypes.byref(wc))

            self.hwnd = user32.CreateWindowExW(
                0, cls_name, cls_name, 0, 0, 0, 0, 0, None, None, hinst, None
            )

            if self.ico_path and os.path.exists(self.ico_path):
                self.hicon = user32.LoadImageW(
                    None, self.ico_path, self.IMAGE_ICON, 0, 0, self.LR_LOADFROMFILE | self.LR_DEFAULTSIZE
                )
            if not self.hicon:
                self.hicon = user32.LoadIconW(None, 32512)  # IDI_APPLICATION

            nid = NOTIFYICONDATAW()
            nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
            nid.hWnd = self.hwnd
            nid.uID = 1
            nid.uFlags = self.NIF_MESSAGE | self.NIF_ICON | self.NIF_TIP
            nid.uCallbackMessage = self.WM_TRAYICON
            nid.hIcon = self.hicon
            nid.szTip = self.tooltip
            self._nid = nid
            shell32.Shell_NotifyIconW(self.NIM_ADD, ctypes.byref(nid))

            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        except Exception:
            pass

    def _show_menu(self, user32, hwnd):
        hmenu = user32.CreatePopupMenu()
        if not hmenu:
            return
        try:
            user32.AppendMenuW(hmenu, self.MF_STRING, 1, "แสดงหน้าต่างสถานะ")
            user32.AppendMenuW(hmenu, self.MF_STRING, 2, "เปิด / กลับไปหน้าเว็บ")
            user32.AppendMenuW(hmenu, self.MF_SEPARATOR, 0, None)
            user32.AppendMenuW(hmenu, self.MF_STRING, 3, "ปิดโปรแกรม")

            pt = wintypes.POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            user32.SetForegroundWindow(hwnd)
            cmd = user32.TrackPopupMenu(
                hmenu,
                self.TPM_LEFTALIGN | self.TPM_BOTTOMALIGN | self.TPM_RETURNCMD,
                pt.x,
                pt.y,
                0,
                hwnd,
                None,
            )
            if cmd == 1:
                self.on_show()
            elif cmd == 2:
                self.on_open_web()
            elif cmd == 3:
                self.on_exit()
        finally:
            user32.DestroyMenu(hmenu)


class HelperStatusWindow:
    def __init__(self, server: ThreadingHTTPServer, start_minimized: bool = False):
        self.server = server
        self.root = tk.Tk()
        self.root.title("Transport PDF Helper v2.9")
        self.root.configure(bg="#0b1120")
        self.root.resizable(False, False)

        width, height = 470, 340
        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        pos_x = max(0, (screen_w - width) // 2)
        pos_y = max(0, (screen_h - height) // 2)
        self.root.geometry(f"{width}x{height}+{pos_x}+{pos_y}")

        ico_path = resource_path("Logo_SBPAO.ico")
        if os.path.exists(ico_path):
            try:
                self.root.iconbitmap(ico_path)
            except Exception:
                pass

        # Top orange accent bar
        tk.Frame(self.root, bg="#f97316", height=4).pack(fill="x")

        container = tk.Frame(self.root, bg="#0b1120", padx=22, pady=18)
        container.pack(fill="both", expand=True)

        # Header with SBPAO Logo
        header = tk.Frame(container, bg="#0b1120")
        header.pack(fill="x", pady=(0, 14))

        self.logo_photo = None
        png46_path = resource_path("Logo_SBPAO_46.png")
        png_path = resource_path("Logo_SBPAO.png")
        if os.path.exists(png46_path):
            try:
                self.logo_photo = tk.PhotoImage(file=png46_path)
                tk.Label(header, image=self.logo_photo, bg="#0b1120").pack(side="left", padx=(0, 12))
            except Exception:
                pass
        elif os.path.exists(png_path):
            try:
                self.logo_photo = tk.PhotoImage(file=png_path).subsample(11, 11)
                tk.Label(header, image=self.logo_photo, bg="#0b1120").pack(side="left", padx=(0, 12))
            except Exception:
                pass

        title_col = tk.Frame(header, bg="#0b1120")
        title_col.pack(side="left", fill="x", expand=True)
        tk.Label(
            title_col,
            text="Transport PDF Helper v2.9",
            font=("Segoe UI", 13, "bold"),
            fg="#f8fafc",
            bg="#0b1120",
            anchor="w",
        ).pack(fill="x")
        tk.Label(
            title_col,
            text="สำนักช่าง องค์การบริหารส่วนจังหวัดสระบุรี",
            font=("Segoe UI", 9),
            fg="#94a3b8",
            bg="#0b1120",
            anchor="w",
        ).pack(fill="x", pady=(2, 0))

        # Status card
        status_card = tk.Frame(
            container,
            bg="#111827",
            highlightbackground="#1e293b",
            highlightthickness=1,
            padx=14,
            pady=12,
        )
        status_card.pack(fill="x", pady=(0, 12))

        status_row = tk.Frame(status_card, bg="#111827")
        status_row.pack(fill="x")
        self.dot_canvas = tk.Canvas(status_row, width=12, height=12, bg="#111827", highlightthickness=0)
        self.dot_canvas.pack(side="left", padx=(0, 8))
        self.dot_oval = self.dot_canvas.create_oval(2, 2, 10, 10, fill="#34d399", outline="")

        self.status_var = tk.StringVar(value=f"กำลังทำงานพร้อมรับคำสั่ง ({HOST}:{ACTIVE_PORT})")
        tk.Label(
            status_row,
            textvariable=self.status_var,
            font=("Segoe UI", 9, "bold"),
            fg="#e2e8f0",
            bg="#111827",
            anchor="w",
        ).pack(side="left", fill="x", expand=True)

        # Instruction box
        guide_card = tk.Frame(
            container,
            bg="#0f172a",
            highlightbackground="#1e293b",
            highlightthickness=1,
            padx=14,
            pady=12,
        )
        guide_card.pack(fill="x", pady=(0, 16))
        tk.Label(
            guide_card,
            text="วิธีใช้งาน",
            font=("Segoe UI", 9, "bold"),
            fg="#38bdf8",
            bg="#0f172a",
            anchor="w",
        ).pack(fill="x")
        tk.Label(
            guide_card,
            text="1. เปิดหน้าเว็บโปรแกรมบนเบราว์เซอร์ (Chrome / Edge)\n"
                 "2. วางพิกัดปลายทาง แล้วกดปุ่ม \"พิมพ์เส้นทางทั้ง 10 จุด (PDF)\"\n"
                 "3. เปิดหน้าต่างนี้ทิ้งไว้ (หรือย่อลง Taskbar) ขณะใช้งาน",
            font=("Segoe UI", 9),
            fg="#cbd5e1",
            bg="#0f172a",
            justify="left",
            anchor="w",
        ).pack(fill="x", pady=(4, 0))

        # Action buttons
        btn_row = tk.Frame(container, bg="#0b1120")
        btn_row.pack(fill="x", side="bottom")

        tk.Button(
            btn_row,
            text="เปิด / กลับไปหน้าเว็บ",
            command=open_or_focus_web_app,
            font=("Segoe UI", 9, "bold"),
            fg="#ffffff",
            bg="#0284c7",
            activebackground="#0ea5e9",
            activeforeground="#ffffff",
            relief="flat",
            padx=14,
            pady=7,
            cursor="hand2",
        ).pack(side="left")

        tk.Button(
            btn_row,
            text="ซ่อนลง Tray",
            command=self.hide_to_tray,
            font=("Segoe UI", 9),
            fg="#cbd5e1",
            bg="#1e293b",
            activebackground="#334155",
            activeforeground="#ffffff",
            relief="flat",
            padx=12,
            pady=7,
            cursor="hand2",
        ).pack(side="right")

        self.root.protocol("WM_DELETE_WINDOW", self.hide_to_tray)

        self.tray = Win32TrayIcon(
            ico_path=ico_path,
            tooltip=f"Transport PDF Helper v2.9 ({HOST}:{ACTIVE_PORT})",
            on_show=self.focus,
            on_open_web=open_or_focus_web_app,
            on_exit=lambda: self.root.after(0, self.shutdown),
        )
        self.tray.start()

        if start_minimized:
            self.root.withdraw()

    def hide_to_tray(self):
        try:
            self.root.withdraw()
        except Exception:
            pass

    def set_status(self, text: str, dot_color: str = "#34d399"):
        def _apply():
            self.status_var.set(text)
            self.dot_canvas.itemconfig(self.dot_oval, fill=dot_color)

        try:
            self.root.after(0, _apply)
        except Exception:
            pass

    def focus(self):
        def _bring():
            self.root.deiconify()
            self.root.lift()
            self.root.attributes("-topmost", True)
            self.root.after(200, lambda: self.root.attributes("-topmost", False))

        try:
            self.root.after(0, _bring)
        except Exception:
            pass

    def shutdown(self):
        try:
            if hasattr(self, "tray") and self.tray is not None:
                self.tray.stop()
        except Exception:
            pass
        try:
            self.server.shutdown()
            self.server.server_close()
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass

    def run(self):
        self.root.mainloop()


def main():
    global UI_APP, ACTIVE_PORT
    existing_port = find_existing_helper_port()
    if existing_port is not None:
        # Focus existing instance window if already running
        try:
            req = urllib.request.Request(f"http://{HOST}:{existing_port}/focus", data=b"{}", method="POST")
            urllib.request.urlopen(req, timeout=1)
        except Exception:
            pass
        sys.exit(0)

    server = None
    for port in HELPER_PORTS:
        try:
            server = ThreadingHTTPServer((HOST, port), HelperHandler)
            ACTIVE_PORT = port
            break
        except OSError:
            continue

    if server is None:
        sys.exit(1)

    print("============================================================")
    print("  Transport Distance PDF Helper v2.9 (Single PDF + Excel)")
    print(f"  Listening on http://{HOST}:{ACTIVE_PORT}")
    print("============================================================")

    if "--headless" in sys.argv:
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nStopped.")
            server.server_close()
        return

    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()

    start_minimized = "--minimized" in sys.argv
    UI_APP = HelperStatusWindow(server, start_minimized=start_minimized)
    UI_APP.run()


if __name__ == "__main__":
    main()
