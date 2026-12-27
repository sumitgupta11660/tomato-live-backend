"""Run the HTTP server and durable queue consumer on one Render instance."""
import os
import signal
import subprocess
import sys
import time


def main():
    children = []
    stopping = False

    def stop(signum, frame):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        worker = subprocess.Popen([sys.executable, "manage.py", "dispatch_worker"])
        children.append(worker)
        web = subprocess.Popen([
            sys.executable, "-m", "gunicorn", "tomato.wsgi:application",
            "--bind", "0.0.0.0:" + os.getenv("PORT", "10000"),
            "--workers", "2", "--threads", "8", "--worker-class", "gthread", "--timeout", "120",
        ])
        children.append(web)
        while not stopping:
            if web.poll() is not None:
                return web.returncode or 1
            if worker.poll() is not None:
                print("Dispatch worker stopped; restarting", flush=True)
                time.sleep(2)
                worker = subprocess.Popen([sys.executable, "manage.py", "dispatch_worker"])
                children[0] = worker
            time.sleep(1)
    finally:
        for child in children:
            if child.poll() is None:
                child.terminate()
        for child in children:
            try:
                child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
    return 0


if __name__ == "__main__":
    sys.exit(main())
