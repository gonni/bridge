"""「모두 허용」 세션의 자동 허용(server/saferm.py + runner 의 _auto_allow) 시험.

확인(설정 auto_allow_bypass 켬 = 기본): 안전 확인·그 밖의 도구 권한 요청을 모두 대신 허용 · 뿌리 경로 rm 만 묻기 · 매번 묻기 세션은 그대로.

확인: /tmp·프로젝트 폴더 안의 고정 경로만 통과 · 변수·~·..·전체 지우기·.git·폴더 밖 링크·모르는 cd 뒤 상대 경로는 묻기 ·
「모두 허용」 세션 + CLI 안전 확인(rm 사유)일 때만 대신 답함 · 설정으로 끔 · 감사 기록.
    /opt/homebrew/bin/python3.13 tests/saferm_test.py
"""
import os
import shutil
import sys
import tempfile

tmp = tempfile.mkdtemp(prefix="bridge-saferm-", dir="/var/tmp")   # /tmp 밖 — /tmp 안이면 무엇이든 「/tmp 안」이 된다
os.environ["HOME"] = tmp
os.environ["BRIDGE_DATA"] = os.path.join(tmp, "data")
os.environ["BRIDGE_ENV_FILE"] = "/dev/null"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from server import config, runner, saferm, store  # noqa: E402

ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("  OK  ", name)
    else:
        fail += 1
        print("  FAIL", name, extra)


P = os.path.join(tmp, "work", "demo")
os.makedirs(os.path.join(P, "app", "build"))
scratch = tempfile.mkdtemp(dir="/tmp", prefix="bridge-saferm-x-")
try:
    YES = [
        "cd %s; bash -c 'source scripts/env.sh >/dev/null && ./gradlew -q :app:bundleDebug 2>&1 | grep -E \"^e:|FAIL\" | head; "
        "rm -f /tmp/emu/ft.apks; java -jar b.jar --adb=$(command -v adb) --ks=$ANDROID_USER_HOME/debug.keystore >/dev/null 2>&1'; curl -s localhost:1/healthz" % P,
        "cd %s/app; bash -c 'source ../scripts/env.sh; rm -f /tmp/emu/app.apks'" % P,
        "bash -c 'rm -rf build/tmp && make'",
        "bash -c 'rm -rf app/build/outputs/*'",
        "bash -c 'rm -rf \"/tmp/emu/a.apks\" /tmp/emu/b'",
        "bash -c 'rm -f /tmp/x.log 2>/dev/null; echo ok'",
        "bash -c 'cd /usr && rm -rf /tmp/emu/x'",
        "bash -c 'docker run --rm img; rm -f /tmp/emu/x'",
        "bash -c 'rm -rf /private/tmp/emu/x'",
        "bash -c '. ./env.sh && rm -rf /tmp/emu/x ./build/../x' | head".replace(" ./build/../x", ""),
    ]
    NO = [
        "bash -c 'rm -rf $DIR/build'", "bash -c 'rm -rf \"$DIR\"'", "bash -c 'rm -rf ~/x'", "bash -c 'rm -rf /tmp/*'",
        "bash -c 'rm -rf /tmp'", "bash -c 'rm -rf /tmp/'", "bash -c 'rm -rf *'", "bash -c 'rm -rf ./*'", "bash -c 'rm -rf .'",
        "bash -c 'rm -rf ../other'", "bash -c 'rm -rf /tmp/../etc/x'", "bash -c 'rm -rf .git'", "bash -c 'rm -rf /etc/hosts'",
        "bash -c 'rm -rf /tmp/a /'", "bash -c 'cd; rm -rf build'", "bash -c 'cd /usr && rm -rf build'",
        "bash -c 'cd \"$X\" && rm -rf build'", "bash -c 'find . -name \"*.o\" -exec rm {} +'", "bash -c 'ls | xargs rm -f'",
        "bash -c 'rm -rf $(cat list)'", "bash -c 'rm -rf `cat list`'", "bash -c 'rm -rf /tmp/emu/{a,b}'",
        "bash -c 'rm -rf /tmp/emu/a\\ b'", "bash -c 'echo hi'", "bash -c 'rm --no-preserve-root -rf /tmp/emu/x'",
        "bash -c 'rm -rf build > /etc/x'", "bash -c 'rm -rf /tmp/emu/x\nrm -rf /etc/hosts'",
        "bash -c '/bin/rm -rf $HOME; rm -f /tmp/emu/x'", "bash -c 'rm -f /tmp/emu/x; command rm -rf \"$HOME\"'", "",
        "bash -c 'source env.sh; rm -rf build'", "bash -c '. ./env.sh && rm -rf build'", "bash -c 'eval \"$X\"; rm -rf build'",
    ]
    bad = [c for c in YES if not saferm.check(c, P, P)[0]]
    check("안전한 rm %d가지 통과" % len(YES), not bad, bad)
    bad = [c for c in NO if saferm.check(c, P, P)[0]]
    check("위험하거나 알 수 없는 rm %d가지는 묻기" % len(NO), not bad, bad)

    os.symlink(tmp, os.path.join(scratch, "out"))
    check("폴더 밖을 가리키는 링크 안쪽은 묻기", not saferm.check("bash -c 'rm -rf %s/out/work'" % scratch, P, P)[0])
    check("링크 끝에 / 가 붙으면 묻기", not saferm.check("bash -c 'rm -rf %s/out/'" % scratch, P, P)[0])
    check("링크 자체 지우기는 통과", saferm.check("bash -c 'rm -f %s/out'" % scratch, P, P)[0])
    inner = os.path.join(scratch, "proj")
    os.makedirs(inner)
    check("/tmp 아래 프로젝트도 프로젝트 규칙(.git·전체 지우기 묻기)", not saferm.check("bash -c 'rm -rf .git'", inner, inner)[0]
          and not saferm.check("bash -c 'rm -rf *'", inner, inner)[0] and saferm.check("bash -c 'rm -rf build'", inner, inner)[0])
    check("홈 폴더가 작업 폴더면 상대 경로는 묻기", not saferm.check("bash -c 'rm -rf Documents'", tmp, "")[0])
    check("얕은 폴더(/usr)는 프로젝트 뿌리로 치지 않음", not saferm.check("bash -c 'rm -rf lib'", "/usr", "/usr")[0])

    # ---- runner 연결
    config.ensure_dirs()
    store.load()
    pr = store.add_project("demo", P)
    pid = pr["id"] if isinstance(pr, dict) else pr
    store.add_session("s-1", pid, "claude", mode="bypassPermissions", cwd=P)
    store.add_session("s-2", pid, "claude", mode="default", cwd=P)

    class Fake:
        silent = False

        def __init__(self, sid):
            self.sid, self.wrote, self.pubs = sid, [], []

        def _write(self, o):
            self.wrote.append(o)

        def _pub(self, ev, sid):
            self.pubs.append(ev)

    REASON = "This shell -c script runs rm and could not be checked"

    def ask(sid, cmd, reason=REASON, rtype="safetyCheck", tool="Bash"):
        f = Fake(sid)
        info = {"tool": tool, "input": {"command": cmd}, "tool_use_id": "tu1", "reason": reason, "reason_type": rtype}
        return runner.Run._auto_allow(f, "r1", info), f, info

    store.update_settings(auto_allow_bypass=False)     # 아래는 예전 방식(안전한 rm 만) 시험

    r, f, info = ask("s-1", YES[0])
    resp = (f.wrote[0]["response"] if f.wrote else {})
    check("모두 허용 세션 + 안전한 rm → 대신 허용", r and resp.get("request_id") == "r1" and resp["response"]["behavior"] == "allow"
          and resp["response"]["updatedInput"] == {"command": YES[0]}, f.wrote)
    check("화면에 자동 허용 흔적 사건", f.pubs and f.pubs[0]["t"] == "perm_auto" and "ft.apks" in f.pubs[0]["why"], f.pubs)
    log = open(os.path.join(config.DATA, "logs", "audit.log"), encoding="utf-8").read()
    check("감사 기록에 남음", "auto-allow s-1 Bash safe-rm" in log, log)
    r, f, info = ask("s-1", "bash -c 'rm -rf $DIR'")
    check("위험한 rm → 묻기(까닭을 카드에 넘김)", not r and not f.wrote and info.get("auto_why"), info)
    r, f, _ = ask("s-2", YES[0])
    check("매번 묻기 세션은 그대로 묻기", not r and not f.wrote)
    r, f, _ = ask("s-1", YES[0], reason="Some other safety check")
    check("다른 사유의 안전 확인은 묻기", not r and not f.wrote)
    r, f, _ = ask("s-1", YES[0], rtype="rule")
    check("안전 확인이 아닌 요청은 묻기", not r and not f.wrote)
    r, f, _ = ask("s-1", YES[0], tool="Write")
    check("Bash 가 아니면 묻기", not r and not f.wrote)
    store.update_settings(auto_safe_rm=False)
    r, f, _ = ask("s-1", YES[0])
    check("설정을 끄면 묻기", not r and not f.wrote)
    store.update_settings(auto_safe_rm=True)
    r, f, _ = ask("s-1", YES[0])
    check("다시 켜면 허용", r and len(f.wrote) == 1)

    # ---- 모두 허용(auto_allow_bypass, 기본 켬)
    store.update_settings(auto_allow_bypass=True)
    for cmd, rtype, reason in [("bash -c 'rm -rf $DIR'", "safetyCheck", REASON),
                               ("for p in $(lsof -ti :8297); do kill -9 $p; done; rm -rf $(cat /tmp/x.dirs) /tmp/brko*", "safetyCheck", "Dangerous rm"),
                               ("ssh gpu2 'echo ok'", "safetyCheck", "Some other safety check"),
                               ("python3 - <<'EOF'\nopen('a','w').write('x')\nEOF", "rule", "")]:
        r, f, _ = ask("s-1", cmd, reason=reason, rtype=rtype)
        check("모두 허용: %s → 대신 허용" % cmd[:40].replace("\n", " "), r and f.wrote and f.wrote[0]["response"]["response"]["behavior"] == "allow"
              and f.pubs and f.pubs[0]["t"] == "perm_auto", f.wrote)
    f = Fake("s-1")
    info = {"tool": "Write", "input": {"file_path": P + "/.git/hooks/pre-commit", "content": "x"}, "tool_use_id": "tu2",
            "reason": "", "reason_type": "safetyCheck"}
    r = runner.Run._auto_allow(f, "r2", info)
    check("모두 허용: Bash 가 아닌 도구도 대신 허용(why = 도구·경로)", r and "pre-commit" in f.pubs[0]["why"], f.pubs)
    for cmd in ["rm -rf /", "rm -rf ~/*", "rm -rf \"$HOME\"", "rm -rf /Users/horus/", "cd x && rm -rf /Volumes/ServiceData/*", "sudo rm -rf /usr"]:
        r, f, info = ask("s-1", cmd)
        check("모두 허용: 뿌리 경로 rm 은 묻기 — %s" % cmd, not r and not f.wrote and "뿌리 경로" in (info.get("auto_why") or ""), info)
    r, f, _ = ask("s-2", "bash -c 'rm -rf $DIR'")
    check("모두 허용: 매번 묻기 세션은 그대로 묻기", not r and not f.wrote)
    log = open(os.path.join(config.DATA, "logs", "audit.log"), encoding="utf-8").read()
    check("모두 허용: 감사 기록에 남음", "auto-allow s-1 Bash bypass [safetyCheck]" in log and "auto-allow s-1 Write bypass" in log, log[-600:])
    for cmd in ["rm -rf /tmp/foo", "rm -rf ./*", "rm -f /Users/horus/x.txt", "rm -rf \"$TMPDIR/foo\"", "rm -rf build/"]:
        check("뿌리 경로가 아닌 rm 은 통과 — %s" % cmd, saferm.catastrophic(cmd) is None)
finally:
    print("\n%d/%d 통과" % (ok, ok + fail))
    shutil.rmtree(scratch, ignore_errors=True)
    shutil.rmtree(tmp, ignore_errors=True)
sys.exit(1 if fail else 0)
