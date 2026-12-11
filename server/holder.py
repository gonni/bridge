"""CLI 붙잡이(holder) — tmux 세션 안에서 claude 프로세스 하나를 Bridge 서버와 따로 살려 둔다(2026-12-07).

  python3 holder.py <실행 폴더>

Bridge 서버와는 파이프가 아니라 파일로만 주고받는다. 그래서 서버가 죽거나 다시 떠도 claude 는 하던 턴을 계속한다.
  spec.json  (서버가 씀)  args · cwd · env · errlog
  in.jsonl   (서버가 덧붙임) → claude stdin. {"type": "bridge_close"} 줄이면 stdin 을 닫는다(정상 종료).
  out.jsonl  (여기서 덧붙임) ← claude stdout 그대로. 서버는 읽은 위치를 기억했다가 다시 뜨면 이어서 읽는다.
  pid.json   (여기서 씀)  {"holder", "claude", "t"} — claude 를 띄운 직후
  rc         (여기서 씀)  claude 종료 코드 — out.jsonl 을 다 쓴 뒤에 생긴다(서버는 이 파일을 보고 끝을 안다)
claude 의 stderr 는 서버의 세션 기록(errlog)에 「ERR 」를 붙여 덧붙인다.

표준 라이브러리만 쓴다 — 서버 코드(~/opt/bridge)가 배포로 바뀌어도 이미 돌고 있는 붙잡이는 영향을 받지 않는다.
SIGHUP 은 무시한다(tmux 서버가 죽거나 창이 닫혀도 claude 는 산다). 끄기는 서버가 in.jsonl 의 bridge_close,
또는 claude 프로세스 묶음에 직접 신호를 보낸다.
"""
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time

_RESULT = re.compile(rb'\{\s*"type"\s*:\s*"result"')


def say(msg):
    try:
        print(time.strftime("%H:%M:%S ") + msg, flush=True)
    except Exception:      # tmux 창이 없으면(EIO) 조용히 넘어간다
        pass


def write_atomic(path, text):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        f.write(text)
    os.replace(tmp, path)


def main(rundir):
    spec = json.load(open(os.path.join(rundir, "spec.json"), encoding="utf-8"))
    inp = os.path.join(rundir, "in.jsonl")
    outp = os.path.join(rundir, "out.jsonl")
    errlog = spec.get("errlog") or os.path.join(rundir, "err.log")
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    proc = subprocess.Popen(spec["args"], cwd=spec["cwd"], env=spec["env"], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True, bufsize=0)
    write_atomic(os.path.join(rundir, "pid.json"),
                 json.dumps({"holder": os.getpid(), "claude": proc.pid, "t": time.time()}))
    say("claude 시작 pid=%d  세션 %s" % (proc.pid, spec.get("sid", "")))
    say("폴더 %s" % spec["cwd"])

    st = {"pending": 0, "last_out": time.time()}
    lock = threading.Lock()

    def forward(sig, _frm):
        try:
            os.killpg(proc.pid, sig)
        except Exception:
            pass
    signal.signal(signal.SIGTERM, forward)
    signal.signal(signal.SIGINT, forward)

    def pump_in():
        f = open(inp, "rb")
        buf = b""
        while True:
            chunk = f.read(1 << 16)
            if not chunk:
                if proc.poll() is not None:
                    return
                time.sleep(0.03)
                continue
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                if not line.strip():
                    continue
                if line.startswith(b'{"type": "bridge_close"'):
                    say("끄기 요청 — 입력을 닫음")
                    try:
                        proc.stdin.close()
                    except Exception:
                        pass
                    return
                if line.startswith(b'{"type": "user"'):
                    with lock:
                        st["pending"] += 1
                    say("메시지 받음")
                try:
                    proc.stdin.write(line + b"\n")
                    proc.stdin.flush()
                except (BrokenPipeError, ValueError, OSError):
                    return

    def pump_out():
        out = open(outp, "ab", buffering=0)
        for line in proc.stdout:
            out.write(line if line.endswith(b"\n") else line + b"\n")
            with lock:
                st["last_out"] = time.time()
                if _RESULT.match(line):
                    st["pending"] = max(0, st["pending"] - 1)
                    say("턴 끝")
        out.close()

    def pump_err():
        with open(errlog, "a", encoding="utf-8") as log:
            for raw in proc.stderr:
                line = raw.decode("utf-8", "replace").rstrip()
                if line:
                    log.write("ERR " + line + "\n")
                    log.flush()

    def keep_awake():
        """턴이 도는 동안 Mac 이 잠들지 않게 — 서버가 내려가 있어도(서버의 caffeinate 는 서버와 함께 끝난다)."""
        caff = None
        while proc.poll() is None:
            with lock:
                busy = st["pending"] > 0 and time.time() - st["last_out"] < 600
            if busy and (caff is None or caff.poll() is not None):
                caff = subprocess.Popen(["/usr/bin/caffeinate", "-i", "-w", str(proc.pid)],
                                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            elif not busy and caff is not None and caff.poll() is None:
                caff.terminate()
                caff = None
            time.sleep(2)
        if caff is not None and caff.poll() is None:
            caff.terminate()

    threading.Thread(target=pump_in, daemon=True).start()
    t_out = threading.Thread(target=pump_out, daemon=True)
    t_out.start()
    t_err = threading.Thread(target=pump_err, daemon=True)
    t_err.start()
    threading.Thread(target=keep_awake, daemon=True).start()
    rc = proc.wait()
    t_out.join(timeout=15)
    t_err.join(timeout=3)
    write_atomic(os.path.join(rundir, "rc"), str(rc))
    say("claude 끝 rc=%s" % rc)


if __name__ == "__main__":
    rd = sys.argv[1]
    try:
        main(rd)
    except Exception as e:
        import traceback
        with open(os.path.join(rd, "holder.log"), "a") as f:
            f.write(time.strftime("%F %T ") + repr(e) + "\n" + traceback.format_exc())
        if not os.path.exists(os.path.join(rd, "rc")):
            write_atomic(os.path.join(rd, "rc"), "-1")
        raise
