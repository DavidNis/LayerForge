"""Desktop launcher for the L4 application (the packaged ``LayerForge.exe``).

Double-clicking the executable opens a small control window, starts the same local server
``python -m layerforge_l1 app`` runs, and opens the UI in the default browser.  The window shows the
address and the projects folder; the server keeps running when browser tabs are closed.  "Stop LayerForge"
(or closing the window) stops it cleanly: a running planning step is stopped first (its result is not
kept, the project is unchanged), other running steps are named and need a confirmation, and requests
being answered (saves, downloads) finish before the server closes.

Where files go (never inside the application folder):

    projects    Documents\\LayerForge (or ``--workspace``)
    log, cache  %LOCALAPPDATA%\\LayerForge\\logs, \\cache

Startup checks: the projects folder must be writable and outside the application
folder; one instance per projects folder (a second launch only reopens the
browser on the running one); an occupied port moves to the next free one.

``--headless`` runs without a window for automated checks of the packaged build:
it prints ``LAYERFORGE_READY <url>`` and serves until stdin is closed.

``--dev`` is the development mode (``scripts/layerforge_dev.pyw``, no rebuild): the same window, run
from the source tree, with a "Restart" button that stops the server cleanly (as "Stop LayerForge"
does), releases the instance lock and starts a fresh process on the same port and projects folder,
so Python changes are loaded.  The browser is not opened again on a restart (reload the page) unless
the port changed.  The packaged executable is unchanged without ``--dev``.
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import uuid
import webbrowser
from pathlib import Path
from typing import Any

os.environ.setdefault("MPLBACKEND", "Agg")  # the bundle contains tkinter; never let matplotlib pick it

APP_NAME = "LayerForge"
PORT_TRIES = 20
EXIT_STARTUP_ERROR, EXIT_ALREADY_RUNNING = 2, 3


class StartupError(Exception):
    """A problem the user can act on (shown in a message box and the log)."""


def local_data() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / APP_NAME


def documents_folder() -> Path:
    """The user's Documents folder (follows OneDrive/known-folder redirection)."""

    if sys.platform == "win32":
        try:
            folder_id = uuid.UUID("{FDD39AD0-238F-46AF-ADB4-6C85480369C7}")  # FOLDERID_Documents
            guid = (ctypes.c_byte * 16).from_buffer_copy(folder_id.bytes_le)
            path = ctypes.c_wchar_p()
            if ctypes.windll.shell32.SHGetKnownFolderPath(guid, 0, None, ctypes.byref(path)) == 0:
                result = Path(path.value)
                ctypes.windll.ole32.CoTaskMemFree(path)
                return result
        except (OSError, AttributeError, ValueError):
            pass
    return Path.home() / "Documents"


def application_folder() -> Path | None:
    """The folder holding the packaged executable and its bundle (None when not packaged)."""

    return Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else None


def check_workspace(workspace: Path) -> Path:
    workspace = workspace.expanduser().resolve()
    app_dir = application_folder()
    if app_dir is not None and workspace.is_relative_to(app_dir):
        raise StartupError(f"The projects folder {workspace} is inside the application folder {app_dir}. "
                           "Choose a folder outside it (--workspace) so projects survive replacing the app.")
    try:
        workspace.mkdir(parents=True, exist_ok=True)
        probe = workspace / f".write-test-{os.getpid()}"
        probe.write_bytes(b"")
        probe.unlink()
    except OSError as error:
        raise StartupError(f"The projects folder {workspace} cannot be created or written: {error}") from None
    return workspace


def setup_log(headless: bool) -> Path:
    """Send output to a log file when there is no console (windowed executable)."""

    logs = local_data() / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    log = logs / "layerforge.log"
    if sys.stdout is None or sys.stderr is None or not headless:
        try:
            if log.exists():
                log.replace(logs / "layerforge.previous.log")
        except OSError:
            pass  # held open by a running instance: append to it instead
        stream = open(log, "a", encoding="utf-8", buffering=1)  # noqa: SIM115 - lives for the process
        sys.stdout = sys.stderr = stream
    print(f"[launcher] {time.strftime('%Y-%m-%d %H:%M:%S')} {APP_NAME} start, pid {os.getpid()}, "
          f"executable {sys.executable}", flush=True)
    return log


class InstanceLock:
    """One running app per projects folder; the record names the running server's URL."""

    def __init__(self, workspace: Path) -> None:
        key = hashlib.sha256(str(workspace).lower().encode()).hexdigest()[:16]
        folder = local_data() / "instances"
        folder.mkdir(parents=True, exist_ok=True)
        self.lock_path, self.record_path = folder / f"{key}.lock", folder / f"{key}.json"
        self.handle: Any = None

    def acquire(self) -> bool:
        handle = open(self.lock_path, "a+b")  # noqa: SIM115 - held until release()
        try:
            if sys.platform == "win32":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            return False
        self.handle = handle
        return True

    def running_url(self) -> str | None:
        """The running app's URL if it answers."""

        try:
            url = json.loads(self.record_path.read_text(encoding="utf-8"))["url"]
            with urllib.request.urlopen(url + "api/info", timeout=3) as response:
                return url if response.status == 200 else None
        except (OSError, ValueError, KeyError):
            return None

    def publish(self, url: str, dev: bool = False) -> None:
        self.record_path.write_text(json.dumps({"url": url, "pid": os.getpid(), "dev": dev}), encoding="utf-8")

    def running_is_dev(self) -> bool:
        """Whether the running app was started in development mode (``--dev``)."""

        try:
            return bool(json.loads(self.record_path.read_text(encoding="utf-8")).get("dev"))
        except (OSError, ValueError, AttributeError):
            return False

    def release(self) -> None:
        if self.handle is not None:
            try:
                self.record_path.unlink(missing_ok=True)
                if sys.platform == "win32":
                    import msvcrt

                    self.handle.seek(0)
                    msvcrt.locking(self.handle.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
            self.handle.close()
            self.handle = None


def bind_server(workspace: Path, port: int, open_folders: bool = False):
    """The app server on ``port``, or on the next free port when it is occupied."""

    from .server import make_server

    candidates = [port + offset for offset in range(PORT_TRIES)] if port else []
    errors = []
    for candidate in [*candidates, 0]:
        try:
            return make_server(workspace, "127.0.0.1", candidate, open_folders=open_folders)
        except OSError as error:
            errors.append(f"{candidate}: {error.strerror or error}")
    raise StartupError("No local port could be opened for the app server:\n" + "\n".join(errors[-3:]))


class Runner:
    """Starts and stops the server; shared by the window and headless mode."""

    def __init__(self, workspace: Path, port: int, open_folders: bool = False) -> None:
        self.workspace, self.port, self.open_folders = workspace, port, open_folders
        self.server: Any = None
        self.thread: threading.Thread | None = None
        self.url = ""
        self.abandoned: list[str] = []
        self.restart_requested = False  # development mode: start a fresh process after stopping

    def start(self) -> str:
        self.server = bind_server(self.workspace, self.port, self.open_folders)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/"
        self.thread = threading.Thread(target=self.server.serve_forever, name="layerforge-http", daemon=True)
        self.thread.start()
        with urllib.request.urlopen(self.url + "api/info", timeout=30) as response:  # the server really answers
            if response.status != 200:
                raise StartupError(f"The app server at {self.url} answered {response.status}")
        print(f"[launcher] serving {self.url} workspace {self.workspace}", flush=True)
        return self.url

    def cancel_planning(self, timeout: float = 20.0) -> list[str]:
        """Stop running planning steps the same way the page's Stop does and wait until they have cleaned up;
        returns the steps still running (not cancellable, or not stopped in time)."""

        if self.server is None:
            return []
        jobs = self.server.app.jobs
        for job in jobs.running():
            if job.cancellable:
                jobs.cancel(job.id)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and any(j.cancellable for j in jobs.running()):
            time.sleep(0.1)
        return self.busy()

    def busy(self) -> list[str]:
        if self.server is None:
            return []
        return [f"{job.kind} ({job.project})" for job in self.server.app.jobs.running()]

    def stop(self) -> None:
        if self.server is not None:
            self.abandoned = self.busy()
            if self.abandoned:
                print(f"[launcher] stopping while running: {self.abandoned}", flush=True)
            lifecycle = self.server.app.lifecycle
            lifecycle.close_now(lifecycle.reason or "stopped")  # later requests are refused (503), not cut off
            self.server.shutdown()  # stop accepting requests; the job thread ends with the process
            if not lifecycle.wait_idle(30):  # a save or download being answered finishes first
                print("[launcher] requests still being answered after 30 s; stopping anyway", flush=True)
            self.server.server_close()
            self.server = None
            print("[launcher] server stopped", flush=True)


def open_folder(path: Path) -> None:
    if sys.platform == "win32":
        os.startfile(path)  # noqa: S606 - the user's own projects folder
    else:
        webbrowser.open(path.as_uri())


def source_folder() -> Path:
    """The ``src`` folder this launcher runs from (development mode)."""

    return Path(__file__).resolve().parents[2]


def restart_process(runner: Runner) -> None:
    """Development mode: start a new launcher process from source on the same port and projects folder."""

    port = int(runner.url.rstrip("/").rsplit(":", 1)[1]) if runner.url else runner.port
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(p for p in (str(source_folder()), env.get("PYTHONPATH", "")) if p)
    command = [sys.executable, "-m", "layerforge_l1.app.launcher", "--dev", "--restarted",
               "--workspace", str(runner.workspace), "--port", str(port)]
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen(command, env=env, cwd=str(source_folder().parent), close_fds=True, creationflags=flags,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print(f"[launcher] restarting from source: {' '.join(command)}", flush=True)


def run_window(runner: Runner, lock: InstanceLock, log: Path, open_browser: bool,
               dev: bool = False, restarted: bool = False) -> int:
    import tkinter as tk
    from tkinter import messagebox, ttk

    if sys.platform == "win32":
        # The taskbar groups windows by process: without an app id of its own a source run shows the
        # python(w).exe icon there, whatever the window icon.  Set before the first window exists.
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                f"LayerForge.{'Development' if dev else 'App'}")
        except (OSError, AttributeError):
            pass
    root = tk.Tk()
    root.title(APP_NAME + (" (development)" if dev else ""))
    static = Path(__file__).resolve().parent / "static"
    try:  # the LayerForge logo (packaging/make_logo.py): title bar and taskbar, every size from the .ico
        if sys.platform == "win32":
            root.iconbitmap(default=str(static / "logo.ico"))
        else:
            root.iconphoto(True, tk.PhotoImage(file=str(static / "logo.png")))
    except tk.TclError:
        pass
    root.resizable(False, False)
    frame = ttk.Frame(root, padding=16)
    frame.grid()
    ttk.Label(frame, text=APP_NAME, font=("Segoe UI", 14, "bold")).grid(row=0, column=0, columnspan=3, sticky="w")
    status = tk.StringVar(value="Starting the local server…")
    ttk.Label(frame, textvariable=status, wraplength=460).grid(row=1, column=0, columnspan=3, sticky="w", pady=(6, 2))
    ttk.Label(frame, text=f"Projects folder: {runner.workspace}", wraplength=460,
              foreground="#555").grid(row=2, column=0, columnspan=3, sticky="w")
    ttk.Label(frame, text="Closing this window stops LayerForge.", foreground="#555").grid(
        row=3, column=0, columnspan=3, sticky="w", pady=(0, 10))
    if dev:
        ttk.Label(frame, text=f"Development mode: running from {source_folder()}. Restart loads code changes "
                              "(then reload the page).", wraplength=460, foreground="#555").grid(
            row=5, column=0, columnspan=4, sticky="w", pady=(10, 0))
    open_button = ttk.Button(frame, text="Open LayerForge", state="disabled", command=lambda: webbrowser.open(runner.url))
    open_button.grid(row=4, column=0, sticky="w")
    ttk.Button(frame, text="Projects folder", command=lambda: open_folder(runner.workspace)).grid(row=4, column=1, padx=8)
    outcome: dict[str, Any] = {}

    def stop_app(restart: bool = False) -> None:
        verb = "Restarting" if restart else "Stopping"
        running = runner.busy()
        if running and not messagebox.askyesno(
                APP_NAME, "LayerForge is still working on:\n  " + "\n  ".join(running)
                + f"\n\n{verb} ends it; that step's result is not saved (your project and earlier "
                  f"steps are kept). {'Restart' if restart else 'Stop'} LayerForge anyway?", icon="warning"):
            return
        status.set(verb + "…")
        root.update_idletasks()
        runner.cancel_planning()  # planning steps stop through their own cancellation (staging removed)
        runner.restart_requested = restart and "url" in outcome
        root.destroy()

    ttk.Button(frame, text="Stop LayerForge", command=stop_app).grid(row=4, column=2, sticky="e")
    if dev:
        ttk.Button(frame, text="Restart", command=lambda: stop_app(restart=True)).grid(row=4, column=3, padx=(8, 0))
    root.protocol("WM_DELETE_WINDOW", stop_app)

    def start_in_background() -> None:
        try:
            outcome["url"] = runner.start()
        except BaseException as error:  # noqa: BLE001 - reported in the window
            traceback.print_exc()
            outcome["error"] = error

    def poll() -> None:
        if "url" in outcome:
            lock.publish(outcome["url"], dev)
            status.set(f"Running at {outcome['url']}")
            open_button.configure(state="normal")
            same_port = outcome["url"].rstrip("/").endswith(f":{runner.port}")
            if open_browser and not (restarted and same_port):  # after a restart the open page just reloads
                webbrowser.open(outcome["url"])
        elif "error" in outcome:
            outcome["failed"] = True
            root.destroy()  # the error is shown once the window has closed (one message box, as before)
        else:
            root.after(150, poll)

    threading.Thread(target=start_in_background, name="layerforge-start", daemon=True).start()
    root.after(150, poll)
    root.mainloop()
    runner.stop()
    if outcome.get("failed"):
        _show_error(f"LayerForge could not start.\n\n{_message(outcome['error'])}\n\nLog: {log}", False)
        return EXIT_STARTUP_ERROR
    return 0


def wait_for_stdin_close() -> None:
    """Return when the controlling process closes stdin, without ever leaving a read pending.

    A blocking read on a Windows pipe stalls every other thread that touches the standard
    handles until it completes; native libraries do that while their DLL loads (seen with
    SciPy's Fortran extension during a proposal), so the server froze mid-job.
    """

    if sys.stdin is not None and sys.platform != "win32":
        sys.stdin.read()
        return
    handle = None
    if sys.stdin is not None:
        import msvcrt
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetFileType.argtypes = [wintypes.HANDLE]
        kernel32.PeekNamedPipe.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
                                           ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
        handle = msvcrt.get_osfhandle(sys.stdin.fileno())
        if kernel32.GetFileType(handle) != 3:  # FILE_TYPE_PIPE; a console or file: run until interrupted
            handle = None
    available = ctypes.c_ulong()
    while True:
        if handle is not None:
            if not kernel32.PeekNamedPipe(handle, None, 0, None, ctypes.byref(available), None):
                return  # the writer closed the pipe
            if available.value:
                os.read(sys.stdin.fileno(), available.value)  # input is ignored; this read never waits
        time.sleep(0.5)


def run_headless(runner: Runner, lock: InstanceLock) -> int:
    url = runner.start()
    lock.publish(url)
    print(f"LAYERFORGE_READY {url}", flush=True)
    try:
        wait_for_stdin_close()
    except KeyboardInterrupt:
        pass
    finally:
        runner.stop()
    return 0


def _message(error: BaseException) -> str:
    return str(error) if isinstance(error, StartupError) else f"{type(error).__name__}: {error}"


def _show_error(text: str, headless: bool) -> None:
    print(f"[launcher] ERROR {text}", file=sys.stderr, flush=True)
    if not headless:
        try:
            import tkinter as tk
            from tkinter import messagebox

            root = tk.Tk()
            root.withdraw()
            messagebox.showerror(APP_NAME, text)
            root.destroy()
        except Exception:  # noqa: BLE001 - no display: the log has the message
            pass


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(prog=APP_NAME, description="Start the LayerForge app and open it in the browser.")
    result.add_argument("--workspace", type=Path, default=None,
                        help=r"projects folder (default: Documents\LayerForge)")
    result.add_argument("--port", type=int, default=8765, help="preferred local port; the next free one is used if taken")
    result.add_argument("--no-browser", action="store_true", help="do not open the browser")
    result.add_argument("--headless", action="store_true", help="no window; serve until stdin closes (automated checks)")
    result.add_argument("--dev", action="store_true",
                        help="development mode: run from source; the window offers Restart to load code changes")
    result.add_argument("--restarted", action="store_true", help=argparse.SUPPRESS)  # set by Restart
    return result


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    log = local_data() / "logs" / "layerforge.log"
    lock: InstanceLock | None = None
    runner: Runner | None = None
    try:
        log = setup_log(args.headless)
        workspace = check_workspace(args.workspace or documents_folder() / APP_NAME)
        lock = InstanceLock(workspace)
        if not lock.acquire():
            url = lock.running_url()
            if url is None and not args.headless:
                # The running copy may be stopping right now (its window was just closed): wait for it.
                for _ in range(40):
                    time.sleep(0.5)
                    if lock.acquire():
                        break
                    url = lock.running_url()
                    if url:
                        break
            if lock.handle is not None:
                print("[launcher] the previous copy has stopped; starting", flush=True)
            elif args.headless:
                _show_error(f"already running for {workspace} at {url}", True)
                return EXIT_ALREADY_RUNNING
            elif url and args.dev and not lock.running_is_dev():
                raise StartupError(f"The packaged LayerForge is already running for {workspace} at {url}. "
                                   "Stop it (Stop LayerForge in its window), then start the development "
                                   "launcher again.")
            elif url:
                print(f"[launcher] already running at {url}", flush=True)
                if not args.no_browser:
                    webbrowser.open(url)
                return 0
            else:
                raise StartupError(f"LayerForge is already running for {workspace} but does not answer yet. "
                                   "Wait a moment and try again.")
        runner = Runner(workspace, args.port, open_folders=not args.headless)
        if args.headless:
            return run_headless(runner, lock)
        return run_window(runner, lock, log, not args.no_browser, dev=args.dev, restarted=args.restarted)
    except BaseException as error:  # noqa: BLE001 - every startup failure is shown, not swallowed
        if isinstance(error, (KeyboardInterrupt, SystemExit)):
            raise
        traceback.print_exc()
        _show_error(f"LayerForge could not start.\n\n{_message(error)}\n\nLog: {log}", args.headless)
        return EXIT_STARTUP_ERROR
    finally:
        if lock is not None:
            lock.release()
        if runner is not None and runner.restart_requested:  # after the lock is free: the new process takes it
            try:
                restart_process(runner)
            except OSError as error:
                _show_error(f"LayerForge could not restart.\n\n{error}\n\nLog: {log}", False)
        print("[launcher] exit", flush=True)
        if runner is not None and runner.abandoned:
            # A job thread is still inside the core (possibly native code); ending the
            # interpreter normally can crash while it holds the output lock.  Everything
            # the app owns is already closed: the server, the lock and the log.
            os._exit(0)


if __name__ == "__main__":  # development mode from source: python -m layerforge_l1.app.launcher --dev
    raise SystemExit(main())
