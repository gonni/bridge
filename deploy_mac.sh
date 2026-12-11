#!/usr/bin/env bash
# macOS 에 설치·갱신: ./deploy_mac.sh [restart|restart-now]
#   코드 ~/opt/bridge(launchd 가 외장 볼륨이 아닌 내장 디스크에서 읽게), 자료 ~/bridge-data, 서버 127.0.0.1:8198.
#   내 환경 값(공개 주소·로컬 모델·GPU 서버 등)은 deploy.env 에 적는다(deploy.env.example 을 복사, git 에는 올리지 않음).
#   deploy.env 는 설치 폴더의 bridge.env 로 복사되어 서버와 관리 명령(bridge·tb)이 함께 읽는다.
#   밖에서 열려면 역방향 프록시(nginx 등)를 127.0.0.1:8198 앞에 둔다 — docs/setup.md.
#   restart 없이 부르면 파일만 바꾼다 — 웹 화면(web/)은 새로 고침으로 바로 반영, 서버(server/)나 deploy.env 를 바꿨으면 restart.
#   restart: 예약(~/bridge-data/restart.request) — 서버가 5초 안에 스스로 launchd 로 다시 뜬다.
#            세션의 claude 는 tmux(소켓 bridge, `tmux -L bridge ls`) 안의 붙잡이(server/holder.py)가 살려 두고 서버와는
#            파일(~/bridge-data/runs/<세션>.<시각>/in·out.jsonl)로 주고받으므로, 재시작에도 턴이 끊기지 않고 다시 뜬 서버가 이어서 붙는다
#            (곁 대화·웹 터미널만 끊김). 밖(일반 터미널)에서는 다시 뜰 때까지 기다렸다 상태를 보여 주고,
#            Bridge 안(세션의 Bash 도구 BRIDGE_SESSION=1 · 웹 터미널 BRIDGE_TERMINAL=1)에서는 예약만 하고 돌아온다.
#   restart-now: 어디서든 바로(launchd bootout → bootstrap).
set -euo pipefail
cd "$(dirname "$0")"
if [ -f deploy.env ]; then set -a; . ./deploy.env; set +a; fi
DEST="${BRIDGE_DEST:-$HOME/opt/bridge}"
DATA="${BRIDGE_DATA:-$HOME/bridge-data}"
LABEL="${BRIDGE_LABEL:-io.github.gonni.bridge}"
PORT="${BRIDGE_PORT:-8198}"
PUBLIC="${BRIDGE_PUBLIC_URL:-}"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
PY=${PY:-/opt/homebrew/bin/python3.13}
mkdir -p "$DEST" "$DATA/logs"
chmod 700 "$DATA"
rsync -a --delete --exclude '__pycache__' server web bin "$DEST/"
if [ -f deploy.env ]; then install -m 600 deploy.env "$DEST/bridge.env"; else rm -f "$DEST/bridge.env"; fi
mkdir -p "$HOME/.local/bin"
ln -sf "$DEST/bin/bridge" "$HOME/.local/bin/bridge"
ln -sf "$DEST/bin/tb" "$HOME/.local/bin/tb"   # 업무 지도 명령줄(자료 ~/bridge-data/tasks)
PUBLIC_XML=""
if [ -n "$PUBLIC" ]; then PUBLIC_XML="
		<key>BRIDGE_PUBLIC_URL</key><string>$PUBLIC</string>"; fi
NEWPLIST=$(mktemp)
cat > "$NEWPLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>Label</key><string>$LABEL</string>
	<key>ProgramArguments</key>
	<array><string>$PY</string><string>-m</string><string>server.app</string></array>
	<key>WorkingDirectory</key><string>$DEST</string>
	<key>ProcessType</key><string>Interactive</string>
	<key>EnvironmentVariables</key>
	<dict>
		<key>PATH</key><string>$HOME/.local/bin:/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
		<key>HOME</key><string>$HOME</string>
		<key>SHELL</key><string>/bin/zsh</string>
		<key>LANG</key><string>ko_KR.UTF-8</string>
		<key>PYTHONUNBUFFERED</key><string>1</string>
		<key>BRIDGE_HOST</key><string>127.0.0.1</string>
		<key>BRIDGE_PORT</key><string>$PORT</string>
		<key>BRIDGE_DATA</key><string>$DATA</string>$PUBLIC_XML
		<key>BRIDGE_LAUNCHD_LABEL</key><string>$LABEL</string>
	</dict>
	<key>RunAtLoad</key><true/>
	<key>KeepAlive</key><true/>
	<key>ThrottleInterval</key><integer>10</integer>
	<key>StandardOutPath</key><string>$DATA/logs/server.log</string>
	<key>StandardErrorPath</key><string>$DATA/logs/server.log</string>
</dict>
</plist>
PL
PLIST_CHANGED=0
cmp -s "$NEWPLIST" "$PLIST" || PLIST_CHANGED=1
mv "$NEWPLIST" "$PLIST"
if [ "$PLIST_CHANGED" = 1 ]; then touch "$DATA/plist.pending"; fi   # launchd가 아직 다시 읽지 않은 plist(다음 재시작은 bootout→bootstrap)
restart_now() {
             launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
             for i in 1 2 3 4 5 6 7 8 9 10; do launchctl print "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || break; sleep 1; done   # 내려갈 때까지(바로 올리면 「Bootstrap failed: 5」)
             launchctl bootstrap "gui/$(id -u)" "$PLIST" || { sleep 3; launchctl bootstrap "gui/$(id -u)" "$PLIST"; }
             rm -f "$DATA/plist.pending"
             sleep 2
             launchctl print "gui/$(id -u)/$LABEL" | grep -E "state =|pid =" | head -2
             curl -s --max-time 5 http://127.0.0.1:$PORT/api/health; echo
}
for a in "$@"; do
  case "$a" in
    restart)
      OLDPID=$(launchctl print "gui/$(id -u)/$LABEL" 2>/dev/null | awk '/^\tpid = /{print $3; exit}')
      if [ -z "$OLDPID" ] || ! curl -s --max-time 3 http://127.0.0.1:$PORT/api/health >/dev/null; then
        restart_now   # 서버가 안 떠 있으면 끊을 턴도 없다
      else
        if [ -e "$DATA/plist.pending" ]; then echo reload > "$DATA/restart.request"; else echo restart > "$DATA/restart.request"; fi
        if [ "${BRIDGE_SESSION:-}" = 1 ] || [ "${BRIDGE_TERMINAL:-}" = 1 ]; then
          echo "재시작을 예약했습니다 — 5초 안에 서버가 스스로 다시 뜹니다(돌고 있는 Claude 턴은 tmux 안에서 계속되고 다시 붙습니다)."
          echo "화면은 잠깐 끊겼다 저절로 다시 붙고, 웹 터미널·곁 대화는 닫힙니다."
        else
          echo "재시작 예약 — 서버가 곧 다시 뜹니다(돌고 있는 턴은 tmux 안에서 계속되고 다시 붙음)."
          for i in $(seq 1 900); do
            NEWPID=$(launchctl print "gui/$(id -u)/$LABEL" 2>/dev/null | awk '/^\tpid = /{print $3; exit}')
            if [ -n "$NEWPID" ] && [ "$NEWPID" != "$OLDPID" ] && [ ! -e "$DATA/restart.request" ] \
               && curl -s --max-time 3 http://127.0.0.1:$PORT/api/health >/dev/null; then
              echo "	pid = $NEWPID"; curl -s --max-time 5 http://127.0.0.1:$PORT/api/health; echo; break
            fi
            [ "$i" = 6 ] && echo "  돌고 있는 턴을 기다리는 중…"
            [ "$i" = 900 ] && echo "  30분이 지나도 턴이 끝나지 않았습니다 — 예약은 남아 있습니다(턴이 끝나면 다시 뜸)."
            sleep 2
          done
        fi
      fi ;;
    restart-now) restart_now ;;
  esac
done
echo "올림 → http://127.0.0.1:$PORT/${PUBLIC:+ (밖 $PUBLIC/)}"
