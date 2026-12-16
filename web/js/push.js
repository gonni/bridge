// 앱 푸시(Web Push) — 휴대폰·다른 컴퓨터에서 브라우저를 닫아 두어도 「끝났습니다 · 응답을 기다립니다」 알림이 오게.
// 서버(server/push.py)는 본문 없는 푸시로 기기를 깨우고, 서비스 워커(web/sw.js)가 Bridge 에서 내용을 가져와 띄운다.
// iPhone·iPad 는 Safari 「공유 → 홈 화면에 추가」로 연 앱에서만 된다(iOS 16.4 이상).
import { h, icon, api, ago, toast, toastErr, U } from './util.js';
import { t, tn } from './i18n.js';

const supported = () => 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window && window.isSecureContext;
const isIOS = () => /iPad|iPhone|iPod/.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
const standalone = () => matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;

function u8(b64) {
  const s = atob(b64.replace(/-/g, '+').replace(/_/g, '/') + '='.repeat((4 - b64.length % 4) % 4));
  return Uint8Array.from(s, (c) => c.charCodeAt(0));
}

function label() {
  const ua = navigator.userAgent;
  const dev = /iPhone/.test(ua) ? 'iPhone' : /iPad/.test(ua) || isIOS() ? 'iPad' : /Android/.test(ua) ? 'Android' : /Mac/.test(ua) ? 'Mac' : /Windows/.test(ua) ? 'Windows' : t('기기');
  const br = /Edg\//.test(ua) ? 'Edge' : /Firefox\//.test(ua) ? 'Firefox' : /Chrome\//.test(ua) ? 'Chrome' : /Safari\//.test(ua) ? 'Safari' : '';
  return `${dev}${br ? ' · ' + br : ''}`;
}

async function registration() {
  return navigator.serviceWorker.register(U('/sw.js'), { scope: U('/') });
}

export async function currentSub() {
  if (!supported()) return null;
  const reg = await navigator.serviceWorker.getRegistration(U('/'));
  return reg ? reg.pushManager.getSubscription() : null;
}

export async function enablePush() {
  if (!supported()) throw new Error(isIOS() && !standalone() ? t('iPhone·iPad 는 Safari 「공유 → 홈 화면에 추가」로 연 Bridge 에서 켤 수 있습니다') : t('이 브라우저는 앱 푸시를 지원하지 않습니다'));
  const perm = await Notification.requestPermission();
  if (perm !== 'granted') throw new Error(t('알림 권한이 허용되지 않았습니다(브라우저 사이트 설정에서 바꿀 수 있음)'));
  const { key } = await api('/api/push/key');
  const reg = await registration();
  await navigator.serviceWorker.ready;
  let sub = await reg.pushManager.getSubscription();
  if (sub) {   // 서버 열쇠가 바뀌었으면 다시 구독
    const k = sub.options && sub.options.applicationServerKey;
    const same = k && btoa(String.fromCharCode(...new Uint8Array(k))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '') === key;
    if (!same) { await sub.unsubscribe(); sub = null; }
  }
  if (!sub) sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: u8(key) });
  await api('/api/push/subscribe', { sub: sub.toJSON(), label: label() });
  return sub;
}

export async function disablePush() {
  const sub = await currentSub();
  if (!sub) return;
  await api('/api/push/unsubscribe', { endpoint: sub.endpoint }).catch(() => { });
  await sub.unsubscribe();
}

/** 설정 창의 「앱 푸시」 칸 */
export function pushSection() {
  const box = h('div.push-box', h('span.faint', t('확인 중…')));
  const draw = async () => {
    let sub = null, info = { subs: [] };
    try { [sub, info] = await Promise.all([currentSub(), api('/api/push/key')]); } catch { }
    const subs = info.subs || [];
    const hint = !supported()
      ? (isIOS() && !standalone()
        ? t('iPhone·iPad: Safari 에서 「공유 → 홈 화면에 추가」로 Bridge 를 앱처럼 연 뒤 여기서 켜세요(iOS 16.4 이상).')
        : t('이 브라우저(또는 http 주소)에서는 앱 푸시를 쓸 수 없습니다.'))
      : null;
    const on = !!sub;
    box.replaceChildren(
      h('div', { style: { display: 'flex', gap: '8px', alignItems: 'center', flexWrap: 'wrap' } },
        h('span', { style: { fontSize: '13px' } }, on ? t('이 기기: 켜짐') : t('이 기기: 꺼짐')),
        supported() ? h('button.btn.small' + (on ? '' : '.primary'), {
          onclick: async (e) => {
            e.currentTarget.disabled = true;
            try { if (on) { await disablePush(); toast(t('이 기기의 앱 푸시를 껐습니다')); } else { await enablePush(); toast(t('앱 푸시를 켰습니다 — 시험 알림을 보내 보세요')); } }
            catch (err) { toastErr(err); }
            draw();
          },
        }, icon('bell'), on ? t('이 기기 끄기') : t('이 기기 켜기')) : null,
        subs.length ? h('button.btn.small', {
          onclick: async () => { try { const r = await api('/api/push/test', {}); toast(tn(r.sent, '시험 알림을 {0}개 기기로 보냈습니다', 'Sent a test notification to {0} device', 'Sent a test notification to {0} devices')); } catch (err) { toastErr(err); } },
        }, t('시험 알림')) : null),
      hint ? h('small.muted', hint) : null,
      subs.length ? h('div.push-subs', subs.map((s) => h('div.push-sub',
        h('span', s.label || s.host), h('span.faint', ` · ${s.host}` + (s.ok ? ' · ' + t('마지막 전달 {0}', ago(s.ok)) : '') + (s.fails ? ' · ' + tn(s.fails, '실패 {0}번', '{0} failure', '{0} failures') : '')),
        h('button.icon-btn.sm', { title: t('이 기기 구독 지우기'), onclick: async () => { await api('/api/push/unsubscribe', { id: s.id }).catch(toastErr); draw(); } }, icon('x'))))) : null,
      h('small.muted', t('세션이 끝나거나 응답을 기다리거나 오류로 멈추면 알립니다. Bridge 화면을 보고 있는 동안에는 보내지 않습니다. 알림 내용(대화 제목)은 푸시 서버를 거치지 않고 기기가 Bridge 에서 직접 가져갑니다.')));
  };
  draw();
  return box;
}

/** 알림을 눌렀을 때 서비스 워커가 창 이동을 못 하면 메시지로 알려 준다 */
export function initPush() {
  if (!('serviceWorker' in navigator)) return;
  navigator.serviceWorker.addEventListener('message', (e) => {
    if (e.data && e.data.t === 'open' && e.data.url) {
      try { const u = new URL(e.data.url); if (u.hash) location.hash = u.hash; } catch { }
    }
  });
}
