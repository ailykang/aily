# -*- coding: utf-8 -*-
"""Authenticated loopback web companion for the floating chat."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
import json
import secrets
import sqlite3
import threading
import urllib.parse
from pathlib import Path

from aily_config import CONFIG
from room_tools import RoomTools, RoomToolError
from remote_workers import RemoteWorkers
from owner_totp import OwnerTOTP, AuthError
from engine import AGENT_MODEL_PRESETS, AUTH_MODE_PROVIDERS, message_session_ref

BASE_DIR = Path(__file__).resolve().parent
TOKEN_FILE = BASE_DIR / 'mobile_access.key'
DEFAULT_PORT = 8770


def get_or_create_mobile_token(token_file=None):
    tf = Path(token_file) if token_file else TOKEN_FILE
    tf.parent.mkdir(parents=True, exist_ok=True)
    if tf.is_file():
        tok = tf.read_text(encoding='ascii', errors='replace').strip()
        if len(tok) >= 16:
            return tok
    tok = secrets.token_urlsafe(24)
    tf.write_text(tok, encoding='ascii')
    return tok


MOBILE_HTML = r"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="referrer" content="no-referrer">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>멀티 AI 플로팅 톡방 · 모바일</title>
<style>
  :root {
    color-scheme:light; --paper:#fff; --canvas:#f4f6f9; --ink:#19243a; --muted:#637083;
    --line:#e3e8ef; --accent:#1762db; --accent-soft:#e5efff; --soft:#edf1f6;
    --danger:#a7323d; --gutter:24px; --rail:244px;
    font-family:SUIT,"SUIT Variable","Apple SD Gothic Neo","Malgun Gothic",system-ui,sans-serif;
    -webkit-font-smoothing:antialiased; font-size:15px;
  }
  * {box-sizing:border-box}
  body {margin:0; height:100vh; height:100dvh; overflow:hidden; color:var(--ink); background:var(--canvas);
    display:grid; grid-template-columns:var(--rail) minmax(0,1fr); grid-template-rows:auto minmax(0,1fr) auto}
  button,select,textarea {font:inherit;color:inherit}
  button,select {cursor:pointer}
  button:focus-visible, select:focus-visible, textarea:focus-visible {outline:2px solid var(--accent);outline-offset:3px}
  button:disabled {opacity:.55; cursor:not-allowed}
  .rail {grid-column:1;grid-row:1/-1;display:flex;flex-direction:column; min-height:0; min-width:0;
    background:var(--paper);border-right:1px solid var(--line);padding:30px 18px 18px}
  .rail-brand {padding:0 10px 26px}
  .brand {font-size:23px;font-weight:800;letter-spacing:-1px;line-height:1.15}
  .brand-sub {font-size:12px;color:var(--muted);margin-top:7px}
  .rail-title {font-size:12px;font-weight:700;color:var(--muted);margin:0 10px 10px}
  .room-nav {display:flex;flex-direction:column;gap:3px;overflow:auto}
  .room-nav button {width:100%;min-height:48px;text-align:left;border:none;background:none;
    border-radius:9px;padding:0 12px;color:#526074;font-size:14px;font-weight:600;display:flex;align-items:center;gap:10px;overflow-wrap:anywhere}
  .room-nav button::before {content:"";display:block;width:8px;height:8px;background:#b2bcc9;border-radius:50%;flex:none}
  .room-nav button[aria-current="true"] {background:var(--accent-soft);color:#1655b5;font-weight:750}
  .room-nav button[aria-current="true"]::before {background:var(--accent)}
  .room-nav button:hover:not([aria-current="true"]) {background:var(--soft)}
  header {grid-column:2;grid-row:1;background:var(--paper);border-bottom:1px solid var(--line);
    display:flex;align-items:center;justify-content:space-between;gap:20px;padding:20px var(--gutter) 18px;min-width:0}
  .header-title {display:flex; flex-direction:column;gap:7px;min-width:0}
  header h1 {font-size:24px;line-height:1.2;font-weight:780;letter-spacing:-.65px;margin:0}
  .room-picker {display:none}
  .actions {display:flex;gap:7px;align-items:center;flex-wrap:wrap; justify-content:flex-end}
  .hbtn {border:1px solid var(--line);background:var(--paper);color:#435063;border-radius:8px;
    padding:0 13px;min-height:42px;font-size:13px;font-weight:670;white-space:nowrap}
  .hbtn:hover {background:var(--soft)}
  .hbtn.report {color:var(--accent);background:#f0f5ff;border-color:#d8e5fa}
  .hbtn.stop {color:var(--danger);background:#fff;border-color:#edd5d8}
  #feed {grid-column:2;grid-row:2;min-width:0;min-height:0;overflow-y:auto;overscroll-behavior:contain;
    padding:28px max(var(--gutter),calc((100% - 890px)/2)) 28px; display:flex;flex-direction:column;gap:24px}
  .msg {align-self:flex-start;max-width:min(100%, 760px);min-width:0;flex:none;
    padding:0;background:transparent;white-space:pre-wrap;overflow-wrap:anywhere;font-size:15px;line-height:1.65}
  .msg .bubble {background:#fff;border:1px solid #e4e9f0;border-radius:3px 15px 15px 15px;padding:14px 17px}
  .msg.user {align-self:flex-end;max-width:min(86%,660px)}
  .msg.user .bubble {background:var(--accent);border:1px solid var(--accent);color:#fff;border-radius:15px 3px 15px 15px}
  .msg.system {align-self:center;text-align:center;max-width:100%;width:fit-content;font-size:12px;line-height:1.5;color:var(--muted)}
  .msg.system .bubble {background:transparent;border:none;padding:0 6px}
  .msg.system .sender::before {display:none}
  .msg.system .meta {justify-content:center;font-size:11px;font-weight:600;margin-bottom:4px}
  .meta {font-size:13px;font-weight:720;margin-bottom:7px;display:flex;align-items:center;flex-wrap:wrap;gap:6px 10px;padding:0 2px}
  .msg.user .meta {justify-content:flex-end}
  .time {color:var(--muted);font-size:12px;font-weight:500}
  .sender {display:inline-flex;align-items:center;gap:7px;color:var(--ink);font-weight:730}
  .sender::before {content:"";height:9px;width:9px;border-radius:50%;background:var(--sender,#8a98aa);flex:none}
  .msg.user .sender::before {display:none}
  .bar {grid-column:2;grid-row:3;min-width:0;background:var(--paper);border-top:1px solid var(--line);
    padding:13px max(var(--gutter),calc((100% - 890px)/2)) max(14px,env(safe-area-inset-bottom));display:flex;flex-direction:column;gap:9px}
  .status-line {display:flex;align-items:center;gap:7px;color:var(--muted);font-size:12px;min-width:0}
  #status {font-size:12px;overflow-wrap:anywhere}
  #status::before {content:"";display:inline-block;width:6px;height:6px;border-radius:50%;margin-right:6px;background:#8091a5;vertical-align:2px}
  #status[data-state="ok"]::before {background:#26824e}
  #status[data-state="error"]::before {background:var(--danger)}
  .chips {display:flex;gap:6px;overflow-x:auto;scrollbar-width:thin;padding:0 2px 4px;min-width:0}
  .chip {flex:none;background:#f1f4f8;border:1px solid #e8edf3;color:#485971;
    padding:0 11px;min-height:44px;border-radius:8px;font-size:12px;font-weight:650;white-space:nowrap}
  .chip:hover {background:var(--accent-soft);color:#1655b5}
  .inrow {display:flex;align-items:stretch;gap:8px;min-width:0}
  textarea {flex:1;min-width:0;min-height:52px;background:#f7f9fc;border:1px solid #dce3ed;
    border-radius:12px;padding:13px 14px;font-size:15px;line-height:1.5;resize:none;height:62px}
  textarea::placeholder {color:#68788c}
  .send {background:var(--accent);color:#fff;border:none;border-radius:10px;min-width:73px;padding:0 15px;font-size:15px;font-weight:740}
  .send:hover {background:#1252be}
  /* Override only the presentation of the unmodified Mac owner approval panel. */
  #windows-jobs-panel {background:var(--paper)!important;color:var(--ink)!important;border:1px solid var(--line)!important;
    border-radius:16px!important;padding:24px!important;max-width:760px!important;box-shadow:0 15px 60px #19243a29}
  #windows-jobs-panel h2 {font-size:21px;line-height:1.4;letter-spacing:-.5px;margin:0 0 12px}
  #windows-jobs-panel h3 {font-size:16px;margin:0 0 6px}
  #windows-jobs-panel p {color:var(--muted)!important}
  #windows-jobs-panel article {border-color:var(--line)!important;border-radius:10px!important}
  #windows-jobs-panel pre {background:var(--canvas)!important;color:var(--ink)!important;border-radius:6px!important;font-family:inherit}
  #windows-jobs-panel select {min-height:40px;border:1px solid var(--line);background:white;border-radius:8px}
  @media(max-width:900px) {
    :root{--gutter:16px}
    body {grid-template-columns:minmax(0,1fr)}
    .rail {display:none}
    header,#feed,.bar {grid-column:1}
    header {padding-top:max(13px,env(safe-area-inset-top));padding-bottom:12px;display:block}
    header h1 {font-size:22px}
    .header-title {flex-direction:row;align-items:center;justify-content:space-between;gap:10px;margin-bottom:13px}
    .room-picker {display:block;min-width:0;max-width:49%}
    #roomSel {width:100%;max-width:100%;min-height:44px;background:var(--soft);border:none;border-radius:8px; padding:0 9px;font-size:14px;font-weight:700}
    .actions {justify-content:flex-start;gap:6px}
    .hbtn { min-height:44px;padding:0 11px;font-size:12px}
    #feed {padding-top:20px;padding-bottom:20px;gap:20px}
    .msg{max-width:100%;font-size:14px}
    .msg.user {max-width:91%}
    .msg .bubble{padding:12px 14px}
    .bar{padding-top:10px;gap:6px}
    .status-line{font-size:11px}
    textarea {font-size:16px;height:56px}
    .send{min-width:62px}
    #windows-jobs-panel {padding:18px!important}
  }
  @media(prefers-reduced-motion:reduce){*{scroll-behavior:auto!important;transition:none!important}}

  /* Messenger direction: compact thread rhythm, quiet avatar rail, familiar composer. */
  :root {--canvas:#edf3f9;--accent:#246bbb;--accent-soft:#e8f1fc;--ink:#202a37;--rail:292px;--gutter:24px}
  .rail {padding:26px 12px 18px}
  .rail-brand {padding:0 12px 26px}
  .brand {font-size:24px}
  .brand-sub {font-size:13px}
  .rail-title{font-size:14px;color:var(--ink);margin:0 12px 11px;font-weight:750}
  .room-nav {gap:3px}
  .room-nav button {position:relative;min-height:60px;padding:8px 12px;gap:12px;border-radius:12px;color:var(--ink);font-size:15px}
  .room-nav button::before{content:attr(data-initial);background:#e9eef4;color:#64768a;border-radius:14px;width:39px;height:39px;display:grid;place-items:center;font-weight:800;font-size:16px}
  .room-nav button[aria-current="true"]::before{background:#d0e3fa;color:#225eab}
  .room-nav button[aria-current="true"]{background:#eff5fd;color:#1655a7}
  .unread-badge{display:inline-flex;align-items:center;justify-content:center;min-width:24px;height:24px;padding:0 6px;border-radius:999px;background:#d92d3f;color:#fff;font-size:12px;font-weight:800;margin-left:auto;flex:none}
  .member-card{display:grid;grid-template-columns:minmax(0,1fr) auto;align-items:center;gap:8px}.member-card>.tool-item:last-child{width:auto;white-space:nowrap}.member-mention{width:100%;min-width:0;display:flex;align-items:center;gap:10px;text-align:left}.member-icon{width:34px;height:34px;display:grid;place-items:center;background:#e3eefb;color:#245b99;border-radius:10px;font-weight:800;flex:none}.member-mention>span:last-child{min-width:0;overflow-wrap:anywhere}.member-mention small{color:#536578;font-size:11px}.room-name{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
  header {padding:13px var(--gutter);min-height:68px}
  .header-title {flex-direction:row;align-items:center;gap:10px}
  header h1{font-size:21px;letter-spacing:-.5px}
  .room-avatar {width:42px;height:42px;border-radius:14px;display:grid;place-items:center;background:#e3ebf6;color:#265a9c;font-size:18px;font-weight:800;flex:none}
  .header-name{min-width:0}
  .header-name small{display:block;color:var(--muted);font-size:12px;margin-top:4px}
  .hbtn{min-height:40px;border-radius:20px;padding:0 14px}
  #feed {gap:14px;padding-top:22px;padding-bottom:22px}
  .msg {display:grid;grid-template-columns:34px minmax(0,1fr);column-gap:9px;row-gap:4px;max-width:min(84%,730px);font-size:14px;line-height:1.6}
  .msg>.avatar{grid-column:1;grid-row:1/3;width:34px;height:34px;border-radius:12px;display:grid;place-items:center;background:#fff;color:#394863;font-size:14px;font-weight:750;box-shadow:0 0 0 1px #dce5ef inset}
  .msg .meta{grid-column:2;grid-row:1;gap:5px 10px;padding:0;margin:0;font-size:12px;line-height:1.45}
  .msg .sender{font-weight:750}
  .msg .sender::before{display:none}
  .msg .bubble{grid-column:2;grid-row:2;padding:10px 13px;line-height:1.58;border:none;box-shadow:0 1px 2px #243b5720;border-radius:4px 15px 15px 15px}
  .msg.user {display:flex;flex-direction:column;align-self:flex-end;max-width:min(79%,660px);gap:4px}
  .msg.user .avatar{display:none}
  .msg.user .bubble{background:#dceafd;border:1px solid #cddff5;color:#1c3659;box-shadow:none;border-radius:15px 4px 15px 15px}
  .msg.user .meta{justify-content:flex-end}
  .msg.system{display:flex;flex-direction:row;align-items:center;justify-content:center;gap:6px;background:#dfe7f0;color:#647286;border-radius:18px;padding:5px 11px;box-shadow:none;margin:4px auto}
  .msg.system .bubble{padding:0;background:none;box-shadow:none;border:none;font-size:11px;line-height:1.35}
  .msg.system .avatar,.msg.system .sender{display:none}
  .msg.system .meta{margin:0;font-size:10px;white-space:nowrap}
  .msg.system .time{font-size:10px}
  .bar{gap:7px;padding-top:9px;padding-bottom:max(12px,env(safe-area-inset-bottom))}
  .status-line{font-size:11px}
  .chips{gap:5px;padding:0 0 3px}
  .chip{background:transparent;border:1px solid #dce4ed;border-radius:17px;padding:0 10px;min-height:36px;color:#42566e;font-size:12px}
  .inrow{gap:7px;align-items:center}
  .compose-field{display:flex;flex:1;min-width:0;align-items:center;border:1px solid #e0e6ec;background:#f5f7fa;border-radius:24px;padding:2px 5px 2px 12px}
  .compose-field:focus-within{border-color:#90b7ea}
  textarea{background:transparent;border:none;min-height:46px;height:46px;padding:11px 5px 9px;font-size:15px;outline:none!important}
  .mention-toggle{width:40px;height:40px;flex:none;border-radius:50%;border:none;color:#456585;background:#e6edf5;font-size:21px;font-weight:700}
  .send{width:48px;height:48px;min-width:48px;padding:0;border-radius:50%;display:grid;place-items:center;font-size:20px}
  .send svg{width:22px;height:22px}
  .send:focus-visible,.mention-toggle:focus-visible{outline:2px solid var(--accent);outline-offset:3px}
  .chips[hidden]{display:none}
  @media(max-width:900px){
    :root{--gutter:14px}
    header{min-height:0;padding:9px 14px 8px}
    .header-title{margin-bottom:7px;gap:8px}
    .room-avatar{display:none}
    header h1{font-size:20px}
    .header-name small{display:none}
    #roomSel{min-height:44px;border-radius:20px;padding:0 12px}
    .actions{gap:6px;justify-content:flex-start}
    .hbtn{min-height:44px;padding:0 12px;border-radius:20px}
    #feed{padding-top:16px;padding-bottom:14px;gap:13px}
    .msg{grid-template-columns:28px minmax(0,1fr);gap:4px 6px;max-width:92%;font-size:14px}
    .msg>.avatar{width:28px;height:28px;border-radius:9px;font-size:12px}
    .msg .bubble{padding:9px 12px}
    .msg.user{max-width:86%}
    .msg.system{max-width:100%}
    .msg.system .bubble{padding:0}
    .bar{padding-top:7px;gap:6px}
    textarea{font-size:16px;height:44px;min-height:44px}
    .chip{min-height:44px}
    .send{width:46px;height:46px;min-width:46px}
    .mention-toggle{width:44px;height:44px}
  }
.workspace-edit{font:inherit;font-size:24px;font-weight:800;color:inherit;border:0;background:transparent;text-align:left;cursor:pointer;padding:0;max-width:100%;overflow-wrap:anywhere}.workspace-edit span{font-size:14px;color:#576c82}

/* Owner room tools: native modal with contained scroll, no new execution surface. */
.tool-dialog { border:0;border-radius:18px;background:#fff;color:#16273f;position:fixed;inset:0;margin:auto;width:min(480px,calc(100vw - 24px));max-height:calc(100dvh - 32px);padding:20px;overflow:auto;box-shadow:0 18px 80px #0d274441; }
.tool-dialog::backdrop{background:#12243f66}
.tool-dialog[open]{display:flex;flex-direction:column;gap:14px}
.tool-title{display:flex;justify-content:space-between;align-items:center;gap:8px}
.tool-title h2{font-size:19px;margin:0}.tool-dialog p{font-size:13px;line-height:1.55;color:#4a5971}
.tool-close{border:0;background:#eef3f9;border-radius:10px;font-size:20px;width:40px;height:40px;cursor:pointer}
.tool-panel{display:flex;flex-direction:column;gap:12px}.tool-panel[hidden]{display:none}
.tool-panel label{display:flex;flex-direction:column;gap:5px;font-size:13px;font-weight:700}
.tool-panel input,.tool-panel textarea,.tool-panel select{font:inherit;font-weight:400;width:100%;border:1px solid #c5d1df;border-radius:8px;padding:10px;background:#fff;color:#16273f}
.tool-panel textarea{min-height:156px;resize:vertical}
.tool-list{display:flex;flex-direction:column;gap:5px;min-height:24px}
.tool-item{width:100%;border:1px solid #dbe3eb;background:#f7f9fc;text-align:left;padding:12px;border-radius:9px;cursor:pointer;min-height:44px;color:#173b70;overflow-wrap:anywhere;font:inherit;font-size:14px}
.tool-primary{border:0;border-radius:10px;background:#235eb3;color:white;min-height:44px;font-size:14px;font-weight:700;cursor:pointer}
.tool-primary:disabled{opacity:.45;cursor:wait}
.tool-status{font-size:12px;min-height:18px;color:#425a74}
.tool-status[data-error=true]{color:#a12e37}
.doc-card{border:1px solid #c8d6e7;background:#fff;color:#235eb3;border-radius:10px;text-align:left;min-height:44px;padding:10px 14px;font-size:13px;cursor:pointer;overflow-wrap:anywhere;max-width:100%;white-space:normal}
.doc-card small{display:block;color:#425a74;margin-top:5px}
@media(max-width:520px){.actions{flex-wrap:wrap}.tool-dialog{padding:16px}}
</style>
</head>
<body>
<aside class="rail" aria-label="대화방 목록">
  <div class="rail-brand"><button type="button" id="workspaceTitle" class="brand workspace-edit" onclick="openTools('workspace')" title="워크스페이스 이름 변경">AILY <span aria-hidden="true">✎</span></button><div class="brand-sub">나의 AI 협업 공간</div></div>
  <button type="button" class="hbtn" onclick="openOtp()">OTP 보안 설정</button><p class="rail-title">대화방</p><nav id="roomNav" class="room-nav" aria-label="대화방"></nav>
</aside>
<header>
  <div class="header-title"><span class="room-avatar" id="roomAvatar" aria-hidden="true">A</span><div class="header-name"><h1 id="roomTitle">멀티 AI 톡방</h1><small id="workspaceSubtitle">AILY 협업 대화</small></div>
    <div class="room-picker"><select id="roomSel" aria-label="대화방 선택" onchange="changeRoom()"></select></div>
  </div>
  <div class="actions">
    <button class="hbtn" type="button" onclick="openOtp()">OTP</button><button class="hbtn" type="button" onclick="openTools('room')">+ 방 만들기</button>
    <button class="hbtn" type="button" onclick="openTools('name')" aria-label="대화방 및 공간 이름 설정">이름 설정</button>
    <button class="hbtn" type="button" onclick="openTools('team')">구성원</button>
    <button class="hbtn" type="button" onclick="openTools('docs')">문서</button>
  <button class="hbtn report" onclick="triggerReport()">중간보고</button>
  <button class="hbtn stop" onclick="stopAll()">이 방 중지</button>
  </div>
</header>
<main id="feed" aria-label="대화 메시지"></main>
<div class="bar">
  <div class="status-line"><div id="status" role="status" aria-live="polite" data-state="waiting">연결 중...</div></div>
  <div class="chips" id="mentions" hidden>
  </div>
  <div class="inrow">
    <button type="button" class="mention-toggle" aria-label="파일 첨부" onclick="document.getElementById('attachFile').click()">＋</button><input type="file" hidden id="attachFile" accept=".png,.jpg,.jpeg,.webp,.pdf,.txt,.md,.csv"><div class="compose-field"><textarea id="txt" aria-label="메시지 입력" placeholder="메시지를 입력하세요"></textarea>
      <button class="mention-toggle" type="button" aria-controls="mentions" aria-expanded="false" aria-label="에이전트 호출 목록" onclick="toggleMentions(this)">@</button>
    </div>
    <button class="send" aria-label="전송" title="전송 (Enter · Shift+Enter 줄바꿈)" onclick="sendMsg()"><svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M4 12L20 4L16 20L12 12L4 12Z" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/><path d="M12 12L20 4" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg></button>
  </div>
</div>
<dialog id="roomTools" class="tool-dialog" aria-labelledby="toolTitle">
 <div class="tool-title"><h2 id="toolTitle"></h2><button type="button" class="tool-close" aria-label="닫기" onclick="closeTools()">×</button></div>
 <section class="tool-panel" id="panel-room" hidden>
   <p>새 대화방은 소유자 전용이며 읽기 전용으로 시작합니다.</p>
   <label>방 이름<input id="newRoomName" maxlength="80" required autocomplete="off"></label>
   <label>방 목적<input id="newRoomPurpose" maxlength="250" autocomplete="off"></label>
   <p>로컬 구성원 선택 (선택 사항 · 실행 권한은 부여하지 않습니다)</p><div id="createMembers" class="tool-list"></div><button class="tool-primary" id="createRoomBtn" onclick="createRoom()">방 만들기</button>
 </section>
 <section class="tool-panel" id="panel-name" hidden>
  <p>현재 대화방의 이름만 변경합니다. 기존 대화, 구성원, 문서, 방 ID 및 접근 권한은 유지됩니다.</p>
  <label>방 이름<input id="renameRoomName" maxlength="80" autocomplete="off"></label>
  <button id="renameRoomBtn" class="tool-primary" onclick="renameRoom()">이름 저장</button>
  <button class="tool-item" onclick="openTools('workspace')">협업 공간 이름 변경 ↗</button><button class="tool-item" id="modeToggle" onclick="toggleRoomMode()">작업 모드 설정</button><button class="tool-item" onclick="toggleRoomPin()">방 상단 고정 / 해제</button><button class="tool-item" id="archiveThis" onclick="archiveCurrent()">현재 방 보관</button><button class="tool-item" onclick="openTools('archive')">보관된 방 복원 ↗</button>
 </section>
 <section class="tool-panel" id="panel-archive" hidden><p>보관된 방의 대화·문서·첨부는 유지됩니다. 복원하려는 방을 선택하세요.</p><div id="archivedList" class="tool-list"></div></section><section class="tool-panel" id="panel-workspace" hidden>
  <p>왼쪽 상단에 표시하는 협업 공간의 이름입니다. 데이터와 권한에는 영향이 없습니다.</p>
  <label>공간 이름<input id="workspaceName" maxlength="80" autocomplete="off"></label>
  <button id="workspaceNameBtn" class="tool-primary" onclick="saveWorkspace()">이름 저장</button>
 </section>
 <section class="tool-panel" id="panel-team" hidden>
  <p>조직 역할 기록입니다. 실제 접근 권한 또는 초대는 별도이며 변경되지 않습니다. 구성원을 누르면 멘션만 입력됩니다.</p>
  <div id="memberList" class="tool-list" aria-label="구성원 목록"></div>
  <button class="tool-item" onclick="openTools('invite')">초대 코드 관리 ↗</button><button class="tool-item" onclick="openTools('workers')">원격 Codex 작업자 ↗</button><button class="tool-item" onclick="showModels()">모델 ↗</button><button class="tool-item" onclick="showAuthModes()">구독 / API ↗</button>
  <label>연결된 에이전트<select id="memberId"></select></label>
  <label>표시 이름<input id="memberName" maxlength="80" autocomplete="off"></label>
  <label>역할<input id="memberRole" maxlength="160" autocomplete="off"></label>
  <button class="tool-primary" id="saveMemberBtn" onclick="saveMember()">역할 저장</button>
 </section>
 <section class="tool-panel" id="panel-invite" hidden>
  <p>초대한 사람은 이 방만 볼 수 있습니다. 초대 전 대화는 보이지 않으며, 실행이나 승인 권한은 없습니다. 코드를 받은 사람이 접속합니다. 계정·이메일 인증은 아직 적용되지 않았으므로 의도한 대상에게만 안전하게 공유하세요. 자동 발송하지 않습니다.</p>
  <div id="inviteList" class="tool-list" aria-label="초대 목록"></div>
  <label>초대 대상 이름<input id="inviteName" maxlength="80" autocomplete="off"></label>
  <label>허용 범위<select id="inviteScope"><option value="read">읽기만</option><option value="post">읽기 + 메시지 작성</option></select></label>
  <label>유효 시간<select id="inviteTTL"><option value="15">15분</option><option value="60" selected>1시간</option><option value="1440">24시간</option></select></label>
  <button id="createInviteBtn" class="tool-primary" onclick="createInvite()">일회용 초대 코드 만들기</button>
  <div id="inviteCodeBox" hidden>
    <p>코드는 이 화면에서만 표시됩니다. 손님에게 서버의 /guest 참여 화면 주소와 코드를 별도로 안전하게 전달하세요.</p>
    <label>일회용 초대 코드<input readonly id="inviteCode" autocomplete="off" spellcheck="false"></label>
    <button class="tool-item" onclick="copyInvite()">코드 복사</button>
  </div>
 </section>
 <section class="tool-panel" id="panel-workers" hidden>
   <p>다른 PC의 Codex 작업자를 이 방에만 연결합니다. 명시적으로 호출한 요청만 전송되며 대화 기록, 세션, 첨부, 다른 방은 공유하지 않습니다. 원격 PC는 회사 승인 및 별도 제한 계정이 필요합니다.</p>
   <div id="workerList" class="tool-list"></div>
   <label>작업자 이름<input id="workerName" maxlength="80" autocomplete="off"></label>
   <button class="tool-primary" id="createWorkerBtn" onclick="createWorker()">일회용 연결 코드 발급</button>
   <div id="workerCodeBox" hidden><p>10분 내 원격 작업자 프로그램에서 한 번만 사용하세요. 코드 전달은 직접 하세요.</p><input readonly id="workerCode" autocomplete="off"><button class="tool-item" onclick="copyWorker()">코드 복사</button></div>
 </section>
 <section class="tool-panel" id="panel-docs" hidden>
  <p>현재 방의 Markdown 문서입니다. 문서 작성 및 수정은 소유자만 가능합니다.</p>
  <div id="documentList" class="tool-list" aria-label="문서 목록"></div>
  <button class="tool-item" onclick="newDocument()">+ 새 문서</button>
  <label>제목<input id="docTitle" maxlength="120" autocomplete="off"></label>
  <label>Markdown 원문<textarea id="docMarkdown" maxlength="64000" placeholder="# 제목"></textarea></label>
  <span id="docRevision" class="tool-status"></span>
  <button class="tool-primary" id="saveDocBtn" onclick="saveDocument()">문서 저장</button>
 </section>
 <div id="toolStatus" class="tool-status" role="status" aria-live="polite"></div>
</dialog>
<script>
const COLORS = { user:'#dbeafe', aily:'#10b981', codex:'#f59e0b', claude:'#a855f7', agy:'#06b6d4', ssh:'#ec4899', cu:'#f43f5e', system:'#94a3b8' };
const LABELS = { user:'나', aily:'AILY (로컬)', codex:'Codex', claude:'Claude', agy:'Antigravity', ssh:'SSH 원격', cu:'Computer Use', system:'시스템' };
const qsToken = new URLSearchParams(location.search).get('token');
if (qsToken) { localStorage.setItem('fc_token', qsToken); const u=new URL(location.href); u.searchParams.delete('token'); history.replaceState(null,'',u.pathname+u.search+u.hash); }
const TOKEN = qsToken || localStorage.getItem('fc_token') || '';
let ROOM = localStorage.getItem('fc_room') || 'main';
let lastSig = '';
let stickBottom = true;
const feed = document.getElementById('feed');
feed.addEventListener('scroll', () => { stickBottom = (feed.scrollHeight - feed.scrollTop - feed.clientHeight) < 60; });

function hdrs() { return { 'Content-Type': 'application/json', 'X-Float-Token': TOKEN }; }
function roomQs() { return 'room_id=' + encodeURIComponent(ROOM); }
async function loadRooms() {
  try {
    const r = await fetch('/api/rooms', { headers: hdrs() });
    if (!r.ok) return;
    const data = await r.json();
    const rooms = data.rooms || [];
    const sel = document.getElementById('roomSel');
    sel.replaceChildren(...rooms.map(rm=>{const o=document.createElement('option');o.value=rm.id;o.dataset.name=(rm.pinned?'📌 ':'')+(rm.name||rm.id);o.dataset.unread=String(rm.unread||0);o.textContent=o.dataset.name+(rm.unread?' ('+rm.unread+')':'');return o;}));
    if (![...sel.options].some(o => o.value === ROOM)) ROOM = (rooms[0] && rooms[0].id) || 'main';
    sel.value = ROOM;
    localStorage.setItem('fc_room', ROOM);
    renderRoomNav();
  } catch (e) {}
}
function renderRoomNav() {
  const sel = document.getElementById('roomSel');
  const nav = document.getElementById('roomNav');
  nav.replaceChildren();
  for (const option of sel.options) {
    const btn = document.createElement('button');
    btn.type = 'button';
    const name=document.createElement('span');name.className='room-name';name.textContent=option.dataset.name||option.textContent;btn.append(name);
    const count=Number(option.dataset.unread)||0;if(count){const badge=document.createElement('span');badge.className='unread-badge';badge.textContent=count>99?'99+':String(count);badge.setAttribute('aria-label',count+' unread messages');btn.append(badge);}
    btn.dataset.initial = Array.from(name.textContent.trim())[0] || "A";
    if (option.value === ROOM) btn.setAttribute('aria-current', 'true');
    btn.addEventListener('click', () => {sel.value = option.value; changeRoom();});
    nav.append(btn);
  }
  document.getElementById('roomTitle').textContent = sel.selectedOptions[0]?.dataset.name || '멀티 AI 톡방';
  document.getElementById('roomAvatar').textContent = Array.from(document.getElementById('roomTitle').textContent.trim())[0] || 'A';
}
function changeRoom() {
  if(document.getElementById('roomTools').open) closeTools();
  ROOM = document.getElementById('roomSel').value || 'main';
  localStorage.setItem('fc_room', ROOM);
  lastSig = ''; feed.replaceChildren(); stickBottom=true;
  renderRoomNav();
  poll();
}
function toggleMentions(btn) {
  const list = document.getElementById('mentions');
  if(list.hidden)loadMentionChoices(ROOM).catch(()=>{});
  list.hidden = !list.hidden;
  btn.setAttribute('aria-expanded', String(!list.hidden));
}
function addTag(t) {
  const el = document.getElementById('txt');
  if (!el.value.includes(t + ' ')) el.value = t + ' ' + el.value;
  el.focus();
}
function fmtTime(ts) {
  const d = new Date((ts || Date.now()/1000) * 1000);
  return d.toTimeString().slice(0, 5);
}
function esc(s) {
  return String(s || '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;');
}
let acknowledged=new Map();
async function acknowledgeRoom(room,msgs){
  if(!msgs.length||document.hidden||room!==ROOM)return;
  const ids=msgs.filter(m=>m.sender!=='user'&&m.role!=='user').map(m=>m.id);
  if(!ids.length)return;const signature=ids.join('|');if(acknowledged.get(room)===signature)return;
  const r=await fetch('/api/room-read',{method:'POST',headers:hdrs(),body:JSON.stringify({room_id:room,message_ids:ids})});
  if(r.ok){acknowledged.set(room,signature);await loadRooms();}
}
async function poll() {
  try {
    const requestedRoom=ROOM;
    const r = await fetch('/api/messages?' + roomQs(), { headers: hdrs() });
    if(r.status===401){feed.replaceChildren();document.getElementById('roomNav').replaceChildren();if(!otpDialog.open)await openOtp();return;}
    if (!r.ok) { document.getElementById('status').dataset.state = 'error'; document.getElementById('status').textContent = '인증 오류 (' + r.status + ')'; return; }
    const data = await r.json();
    if(requestedRoom!==ROOM || data.room_id!==ROOM) return;
    const msgs = data.messages || [];
    const sig = msgs.map(m => m.id + ':' + m.status + ':' + (m.content || '').length + ':' + (m.session_ref?.session_id || '')).join('|');
    document.getElementById('status').dataset.state = 'ok';
    document.getElementById('status').textContent = '실시간 동기화 중 · 메시지 ' + msgs.length + '건';
    if (sig === lastSig) { if(!document.hidden && stickBottom) await acknowledgeRoom(requestedRoom,msgs); return; }
    lastSig = sig;
    feed.innerHTML = msgs.map(m => {
      if(m.meta?.event==='room_attachment' && /^[a-f0-9]{32}$/.test(m.meta.attachment_id||'')){return `<article class="msg user"><button type="button" class="doc-card" data-attachment-id="${m.meta.attachment_id}">첨부 · ${esc(m.meta.name)}<small>열기 / 저장</small></button></article>`;}
      if(m.sender==='system' && m.meta?.event==='room_document_created' && /^[a-f0-9]{32}$/.test(m.meta.document_id||'')){
        return `<article class="msg system"><button type="button" class="doc-card" data-doc-id="${m.meta.document_id}">문서 · ${esc(m.meta.title)}<small>문서 보기 · ${fmtTime(m.created)}</small></button></article>`;
      }
      const cls = m.sender === 'user' ? 'msg user' : (m.sender === 'system' ? 'msg system' : 'msg');
      const c = COLORS[m.sender] || '#94a3b8';
      const lbl = m.meta?.remote_worker ? (m.meta.display_name||m.sender)+' · 원격' : m.role==='guest' ? (m.meta?.display_name||'초대 손님')+' · 게스트' : (LABELS[m.sender] || m.sender);
      const st = (m.status === 'running' || m.status === 'streaming') ? ' · 진행 중...' : '';
      const initial = Array.from(lbl || "?")[0];
      const session = m.session_ref && /^[a-f0-9]{16}$/.test(m.id) ? `<button type="button" class="tool-item" data-session-id="${m.id}">세션에서 보기</button>` : '';
      return `<article class="${cls}" style="--sender:${c}"><span class="avatar" aria-hidden="true">${esc(initial)}</span><div class="meta"><span class="sender">${esc(lbl)}</span><span class="time">${fmtTime(m.created)}${st}</span></div><div class="bubble">${esc(m.content)}${(m.meta?.external_mentions||[]).map(x=>`<small style="display:block">${esc("@"+x.target+" · 멘션 기록 (알림 발송 미확인)")}</small>`).join("")}${session}</div></article>`;
    }).join('');
    for(const button of feed.querySelectorAll('[data-session-id]'))button.addEventListener('click',()=>showMessageSession(requestedRoom,button.dataset.sessionId));
    for(const button of feed.querySelectorAll('[data-attachment-id]'))button.addEventListener('click',()=>openAttachment(requestedRoom,button.dataset.attachmentId));
    for(const button of feed.querySelectorAll('[data-doc-id]')) button.addEventListener('click',()=>openTools('docs',button.dataset.docId));
    if (stickBottom) feed.scrollTop = feed.scrollHeight;
    if(!document.hidden && stickBottom && requestedRoom===ROOM) await acknowledgeRoom(requestedRoom,msgs);
  } catch (e) {
    document.getElementById('status').dataset.state = 'error';
    document.getElementById('status').textContent = 'PC 연결 대기 중...';
  }
}
async function showMessageSession(room,id){
  try {
    const d=await api('/api/message-session?room_id='+encodeURIComponent(room)+'&message_id='+encodeURIComponent(id));
    if(room!==ROOM)return;
    const dialog=document.createElement('dialog'), title=document.createElement('h3'), note=document.createElement('p'), ref=document.createElement('input'), close=document.createElement('button');
    title.textContent='세션에서 보기 · '+(LABELS[d.provider]||d.provider);
    note.textContent='이 메시지의 실제 세션 ID입니다. 모바일에서는 세션 기록을 전송하거나 실행하지 않습니다. 해당 PC의 AILY 데스크톱에서 같은 메시지의 세션 버튼을 눌러 보세요.';
    ref.readOnly=true;ref.value=d.session_id;ref.setAttribute('aria-label','세션 ID');ref.addEventListener('focus',()=>ref.select());
    close.textContent='닫기';close.onclick=()=>dialog.close();dialog.addEventListener('close',()=>dialog.remove());dialog.append(title,note,ref,close);document.body.append(dialog);dialog.showModal();
  }catch(e){if(room===ROOM)alert(e.message);}
}
async function uploadAttachment(file){if(!file)return;if(file.size>10*1024*1024){alert('최대 10MB');return;}if(!confirm('현재 방에 파일을 첨부하시겠습니까? AI 실행은 하지 않습니다.'))return;const room=ROOM;const reader=new FileReader();reader.onload=async()=>{try{await api('/api/room-attachment',{room_id:room,name:file.name,data:String(reader.result).split(',')[1]});if(room===ROOM){lastSig='';await poll();}}catch(e){alert(e.message);}};reader.readAsDataURL(file);}
async function openAttachment(room,id){try{const d=await api('/api/room-attachment?room_id='+encodeURIComponent(room)+'&id='+encodeURIComponent(id));const a=d.attachment;const bytes=Uint8Array.from(atob(a.data),c=>c.charCodeAt(0));const blob=new Blob([bytes],{type:a.mime});const u=URL.createObjectURL(blob);if(a.mime.startsWith('image/')){const dialog=document.createElement('dialog'),pic=document.createElement('img'),close=document.createElement('button');pic.src=u;pic.alt=a.name;pic.style.maxWidth='80vw';pic.style.maxHeight='70vh';close.textContent='닫기';close.onclick=()=>{dialog.close();dialog.remove();};dialog.append(pic,close);document.body.append(dialog);dialog.showModal();}const link=document.createElement('a');link.href=u;link.download=a.name;link.click();setTimeout(()=>URL.revokeObjectURL(u),30000);}catch(e){alert(e.message);}}
document.getElementById('attachFile').onchange=e=>{const f=e.target.files[0];e.target.value='';uploadAttachment(f);};
document.getElementById('txt').addEventListener('paste',e=>{const f=[...(e.clipboardData?.files||[])].find(x=>x.type.startsWith('image/'));if(f){e.preventDefault();uploadAttachment(f);}});
const composer=document.getElementById('txt'), sendButton=document.querySelector('button.send');
let composing=false, sending=false;
composer.addEventListener('compositionstart',()=>{composing=true;});
composer.addEventListener('compositionend',()=>{composing=false;});
composer.addEventListener('keydown',e=>{
  if(e.key!=='Enter'||e.shiftKey||e.isComposing||composing||e.keyCode===229)return;
  e.preventDefault();
  if(!e.repeat)sendMsg();
});
async function sendMsg() {
  if(composing||sending)return;
  const draft=composer.value, text=draft.trim(), room=ROOM;
  if(!text)return;
  sending=true;sendButton.disabled=true;
  try {
    const r=await fetch('/api/send',{method:'POST',headers:hdrs(),body:JSON.stringify({text,room_id:room})});
    if(!r.ok)throw new Error('HTTP '+r.status);
    if(ROOM===room&&composer.value===draft)composer.value='';
    stickBottom=true;
    setTimeout(poll,250);
  } catch(e) {
    alert('전송 결과를 확인할 수 없습니다. 대화방을 확인한 뒤 다시 시도하세요.');
  } finally {sending=false;sendButton.disabled=false;}
}
async function stopAll() {
  await fetch('/api/stop', { method: 'POST', headers: hdrs(), body: JSON.stringify({ room_id: ROOM }) });
  setTimeout(poll, 250);
}
async function triggerReport() {
  await fetch('/api/checkin', { method: 'POST', headers: hdrs(), body: JSON.stringify({ room_id: ROOM }) });
  setTimeout(poll, 300);
}

const dlg=document.getElementById('roomTools'), tstatus=document.getElementById('toolStatus');
let toolRoom='', toolMode='', doc=null, requestId='';
function status(text,error=false){tstatus.textContent=text;tstatus.dataset.error=String(error);}
function clearInviteCode(){document.getElementById('workerCode').value='';document.getElementById('workerCodeBox').hidden=true;document.getElementById('inviteCode').value='';document.getElementById('inviteCodeBox').hidden=true;}
function closeTools(){clearInviteCode();dlg.close();toolRoom='';toolMode='';}
dlg.addEventListener('close',()=>{clearInviteCode();toolRoom='';toolMode='';});
async function api(path,body){
 const r=await fetch(path,{headers:hdrs(),...(body!==undefined?{method:'POST',body:JSON.stringify(body)}:{})});
 const data=await r.json();if(!r.ok||!data.ok)throw new Error((r.status===403?'소유자 인증 필요':r.status===409?'다른 변경과 충돌했습니다. 문서를 다시 열어 주세요.':data.error||'요청 실패')+' ('+r.status+')');return data;
}
function active(room,mode){return dlg.open && toolRoom===room && toolMode===mode;}
function btnItem(parent,label,fn){let b=document.createElement('button');b.type='button';b.className='tool-item';b.textContent=label;b.addEventListener('click',fn);parent.append(b);}
async function openTools(mode,id){
 clearInviteCode();toolRoom=ROOM;toolMode=mode;
 document.getElementById('toolTitle').textContent={room:'새 대화방',team:'방 구성원',docs:'방 문서',name:'대화방 이름 변경',workspace:'협업 공간 이름',invite:'방 초대 관리',workers:'원격 작업자',archive:'보관된 방'}[mode];
 for(const s of ['room','team','docs','name','workspace','invite','workers','archive'])document.getElementById('panel-'+s).hidden=s!==mode;
 status('');if(!dlg.open)dlg.showModal();
 if(mode==='room'){document.getElementById('newRoomName').value='';document.getElementById('newRoomPurpose').value='';const list=document.getElementById('createMembers');list.replaceChildren();document.getElementById('createRoomBtn').disabled=true;try{const d=await api('/api/configured-agents');if(!active(ROOM,'room'))return;for(const a of d.agents){const label=document.createElement('label'),check=document.createElement('input');label.style.cssText='flex-direction:row;align-items:center';check.type='checkbox';check.value=a.agent_id;check.disabled=!a.configured;check.style.width='auto';label.append(check,document.createTextNode(a.display_name+(a.configured?' · 설치 감지, 로그인 미확인':' · 미설정')));list.append(label);}}catch(e){status(e.message,true);}finally{document.getElementById('createRoomBtn').disabled=false;}}
 if(mode==='archive')try{const list=document.getElementById('archivedList');list.replaceChildren();const d=await api('/api/room-archive');if(!d.rooms.length)list.textContent='보관된 방이 없습니다.';for(const r of d.rooms)btnItem(list,r.name+' 복원',()=>restoreRoom(r));}catch(e){status(e.message,true);}
 if(mode==='name'){document.getElementById('archiveThis').disabled=ROOM==='main';document.getElementById('renameRoomName').value=document.getElementById('roomSel').selectedOptions[0]?.textContent||'';}
 if(mode==='workspace'){const inp=document.getElementById('workspaceName'),btn=document.getElementById('workspaceNameBtn');inp.disabled=true;btn.disabled=true;try{await loadWorkspace();inp.value=workspaceName;inp.disabled=false;btn.disabled=false;}catch(e){status(e.message,true);}}
 if(mode==='team'){document.getElementById('memberList').replaceChildren();try{await loadMembers(toolRoom);}catch(e){status(e.message,true);}}
 if(mode==='invite'){document.getElementById('inviteName').value='';document.getElementById('inviteScope').value='read';document.getElementById('inviteTTL').value='60';try{await loadInvites(toolRoom);}catch(e){status(e.message,true);}}
 if(mode==='workers'){document.getElementById('workerName').value='';try{await loadWorkers(toolRoom);}catch(e){status(e.message,true);}}
 if(mode==='docs'){document.getElementById('documentList').replaceChildren();newDocument();try{await loadDocs(toolRoom);if(id&&active(ROOM,'docs'))await selectDocument(id);}catch(e){status(e.message,true);}}
}
async function guarded(buttonId,fn){let b=document.getElementById(buttonId);if(b.disabled)return;b.disabled=true;status('저장 중...');try{await fn();}catch(e){status(e.message,true);}finally{b.disabled=false;}}
async function createRoom(){await guarded('createRoomBtn',async()=>{
 const name=document.getElementById('newRoomName').value.trim();if(!name)throw new Error('방 이름을 입력하세요.');
 const result=await api('/api/rooms',{name,purpose:document.getElementById('newRoomPurpose').value,member_ids:[...document.querySelectorAll('#createMembers input:checked')].map(x=>x.value)});
 closeTools();ROOM=result.room.id;localStorage.setItem('fc_room',ROOM);lastSig='';feed.replaceChildren();stickBottom=true;await loadRooms();await poll();
 });}
async function archiveCurrent(){const room=toolRoom,name=document.getElementById('roomTitle').textContent;if(room==='main'||!confirm(name+' 방을 보관할까요? 자료는 유지되고 실행·외부 접속은 차단됩니다.'))return;try{await api('/api/room-archive',{room_id:room,archived:true,confirm_room_id:room});closeTools();ROOM='main';localStorage.setItem('fc_room',ROOM);lastSig='';feed.replaceChildren();await loadRooms();await poll();}catch(e){status(e.message,true);}}
async function restoreRoom(r){if(!confirm(r.name+' 방을 복원할까요?'))return;try{await api('/api/room-archive',{room_id:r.id,archived:false,confirm_room_id:r.id});await loadRooms();openTools('archive');}catch(e){status(e.message,true);}}
let workspaceName='AILY';
function renderWorkspace(){
 const b=document.getElementById('workspaceTitle');b.replaceChildren(document.createTextNode(workspaceName+' '));
 const icon=document.createElement('span');icon.textContent='✎';icon.setAttribute('aria-hidden','true');b.append(icon);
 b.setAttribute('aria-label',workspaceName+' 이름 변경');
 document.getElementById('workspaceSubtitle').textContent=workspaceName+' 협업 대화';
 document.title=workspaceName+' · 협업 대화';
}
async function loadWorkspace(){const d=await api('/api/workspace-name');workspaceName=d.workspace.display_name;renderWorkspace();}
async function renameRoom(){await guarded('renameRoomBtn',async()=>{
 const room=toolRoom,name=document.getElementById('renameRoomName').value.trim();if(!name)throw new Error('방 이름을 입력하세요.');
 await api('/api/room-name',{room_id:room,name});await loadRooms();
 if(active(room,'name')){status('방 이름을 저장했습니다.');closeTools();}
 });}
async function saveWorkspace(){await guarded('workspaceNameBtn',async()=>{
 const name=document.getElementById('workspaceName').value.trim();if(!name)throw new Error('공간 이름을 입력하세요.');
 const d=await api('/api/workspace-name',{display_name:name});workspaceName=d.workspace.display_name;renderWorkspace();closeTools();
 });}
async function loadInvites(room){
 const d=await api('/api/room-invitations?room_id='+encodeURIComponent(room));if(!active(room,'invite'))return;
 const list=document.getElementById('inviteList');list.replaceChildren();
 for(const m of d.invitations){
 const p=document.createElement('p');p.textContent=m.display_name+' · '+(m.permissions.includes('post')?'읽기 + 메시지 작성':'읽기만')+' · '+({pending:'대기',active:'사용 중',accepted:'수락됨',revoked:'회수됨',expired:'만료됨'}[m.state]||m.state)+' · '+new Date(m.expires*1000).toLocaleString();list.append(p);
 if(!['revoked','expired'].includes(m.state))btnItem(list,m.display_name+' 초대 회수',()=>revokeInvite(room,m.id));
 }if(!d.invitations.length)list.textContent='발급한 초대 코드가 없습니다.';
}
async function createInvite(){await guarded('createInviteBtn',async()=>{
 const room=toolRoom,display_name=document.getElementById('inviteName').value.trim();
 if(!display_name)throw new Error('대상 이름을 입력하세요.');
 const permissions=document.getElementById('inviteScope').value==='post'?['read','post']:['read'];
 const ttl_minutes=Number(document.getElementById('inviteTTL').value);
 const d=await api('/api/room-invitations',{room_id:room,display_name,permissions,ttl_minutes});
 if(!active(room,'invite'))return;document.getElementById('inviteCode').value=d.invitation.invite_code;document.getElementById('inviteCodeBox').hidden=false;await loadInvites(room);status('일회용 코드가 생성되었습니다. 자동 발송되지 않았습니다.');
 });}
async function revokeInvite(room,id){
 if(!confirm('이 초대 코드를 회수하시겠습니까?'))return;
 try{await api('/api/room-invitation-revoke',{room_id:room,id});clearInviteCode();await loadInvites(room);status('초대 회수 완료');}catch(e){status(e.message,true);}
}
async function copyInvite(){let el=document.getElementById('inviteCode');if(!el.value)return;try{await navigator.clipboard.writeText(el.value);status('초대 코드를 복사했습니다.');}catch{el.focus();el.select();status('코드를 직접 복사해 주세요.');}}
async function loadWorkers(room){
 const d=await api('/api/remote-workers?room_id='+encodeURIComponent(room));if(!active(room,'workers'))return;
 const list=document.getElementById('workerList');list.replaceChildren();
 for(const w of d.workers){
   const p=document.createElement('p');p.textContent=w.display_name+' · '+({pending:'연결 대기',paired:'등록됨',expired:'만료',revoked:'연결 해제됨'}[w.state]||w.state)+' · '+(w.last_seen?('마지막 연락 '+new Date(w.last_seen*1000).toLocaleString()):'아직 연결되지 않음')+(w.last_job?' · 최근 요청 '+({queued:'수신 대기',claimed:'수신 확인',done:'완료',failed:'실패',expired:'만료',cancelled:'취소됨'}[w.last_job.state]||w.last_job.state):'');list.append(p);
   if(w.state==='paired')btnItem(list,w.display_name+' 호출 (@'+w.id+')',()=>{closeTools();const box=document.getElementById('txt');box.value='@'+w.id+' '+box.value.replace(/^\s*@rw-[a-f0-9]{16}\s*/, '');box.focus();});
   if(w.state==='revoked'){btnItem(list,'작업자 삭제',async()=>{if(!confirm('작업자 등록 정보만 삭제할까요? 기존 대화는 유지됩니다.'))return;try{await api('/api/remote-worker-delete',{room_id:room,worker_id:w.id,confirmed:true});await loadWorkers(room);status('작업자 삭제 완료');}catch(e){status(e.message,true);}});continue;}
   btnItem(list,'연결 해제 / 제거',async()=>{if(!confirm('작업자 연결을 해제하고 대기 요청을 취소할까요? 이미 전달된 내용은 회수되지 않습니다.'))return;try{await api('/api/remote-worker-revoke',{room_id:room,worker_id:w.id});clearInviteCode();await loadWorkers(room);status('연결 해제 완료');}catch(e){status(e.message,true);}});
 }
 if(!list.children.length)list.textContent='연결된 원격 작업자가 없습니다.';
}
async function createWorker(){await guarded('createWorkerBtn',async()=>{
 const room=toolRoom,display_name=document.getElementById('workerName').value.trim();
 if(!display_name||!confirm('이 방 전용 원격 작업자를 발급하시겠습니까? 명시적으로 호출한 요청만 해당 PC에 전송됩니다.'))return;
 const d=await api('/api/remote-workers',{room_id:room,display_name,confirmed:true});
 if(!active(room,'workers'))return;
 document.getElementById('workerCode').value=d.worker.pair_code;document.getElementById('workerCodeBox').hidden=false;await loadWorkers(room);status('연결 코드 발급 완료. 아직 원격 작업자 연결은 미확인입니다.');
 });}
async function copyWorker(){const el=document.getElementById('workerCode');try{await navigator.clipboard.writeText(el.value);}catch{el.focus();el.select();}}
async function showAuthModes(){
 const room=toolRoom,d=await api('/api/room-auth-modes?room_id='+encodeURIComponent(room));if(!active(room,'team'))return;
 const dialog=document.createElement('dialog'),title=document.createElement('h3'),info=document.createElement('p');dialog.id='authModeDialog';
 title.textContent='구독 / API';info.textContent='현재 방에만 적용됩니다. API는 별도 비용이 발생할 수 있습니다. AGY 계정 로그인만 (API 전환 미지원), AILY 로컬.';dialog.append(title,info);
 for(const [provider,mode] of Object.entries(d.modes)){const label=document.createElement('label'),select=document.createElement('select'),save=document.createElement('button');label.textContent=LABELS[provider]||provider;for(const [value,text] of [['subscription','구독'],['api','API']]){const o=document.createElement('option');o.value=value;o.textContent=text;select.append(o);}select.value=mode;save.textContent='저장';save.onclick=async()=>{try{const value=select.value;if(value==='api'&&!confirm('API 별도 과금 가능성을 확인하셨습니까?'))return;await api('/api/room-auth-modes',{room_id:room,agent_id:provider,mode:value,confirmed:value==='api'});save.textContent='저장됨';}catch(e){alert(e.message);}};label.append(select,save);dialog.append(label);}
 const close=document.createElement('button');close.textContent='닫기';close.onclick=()=>dialog.close();dialog.addEventListener('close',()=>dialog.remove());dialog.append(close);document.body.append(dialog);dialog.showModal();
}
async function showModels(){const room=toolRoom,d=await api('/api/room-models?room_id='+encodeURIComponent(room));if(!active(room,'team'))return;const dialog=document.createElement('dialog');const title=document.createElement('h3');title.textContent='현재 방 모델 설정';dialog.append(title);for(const a of d.agents){const label=document.createElement('label');label.textContent=a.display_name+' (실제 로그인/모델 사용 가능 여부 미검증)';const select=document.createElement('select');for(const v of a.presets){const o=document.createElement('option');o.value=v;o.textContent=v||'CLI 기본값';select.append(o);}if(!a.presets.includes(a.current)){const o=document.createElement('option');o.value=a.current;o.textContent='기존 설정: '+a.current;select.append(o);}select.value=a.current;const save=document.createElement('button');save.textContent='저장';save.onclick=async()=>{try{await api('/api/room-models',{room_id:room,agent_id:a.agent_id,model:select.value});save.textContent='저장됨';}catch(e){alert(e.message);}};label.append(select,save);dialog.append(label);}const close=document.createElement('button');close.textContent='닫기';close.onclick=()=>{dialog.close();dialog.remove();};dialog.append(close);document.body.append(dialog);dialog.showModal();}
async function loadMentionChoices(room){const d=await api('/api/room-members?room_id='+encodeURIComponent(room));if(room!==ROOM)return;const list=document.getElementById('mentions');list.replaceChildren();const ids=d.members.filter(m=>d.agents.some(a=>a.agent_id===m.agent_id&&a.configured));for(const m of ids){const btn=document.createElement('button');btn.className='chip';btn.textContent='@'+m.agent_id;btn.onclick=()=>addTag('@'+m.agent_id);list.append(btn);}if(ids.length){const all=document.createElement('button');all.className='chip';all.textContent='@all';all.onclick=()=>addTag('@all');list.append(all);}else list.textContent='현재 방에 선택된 연결 에이전트가 없습니다.';}
async function toggleRoomPin(){const room=toolRoom;const d=await api('/api/room-pin?room_id='+encodeURIComponent(room));await api('/api/room-pin',{room_id:room,pinned:!d.pinned});await loadRooms();status(d.pinned?'고정 해제':'상단 고정');}
async function toggleRoomMode(){const room=toolRoom;const d=await api('/api/room-mode?room_id='+encodeURIComponent(room));const mode=d.mode==='work'?'read-only':'work';if(mode==='work'&&!confirm('현재 방의 직접 소유자 요청에만 작업 모드를 허용합니다. CLI가 파일을 수정할 수 있습니다. 계속할까요?'))return;const updated=await api('/api/room-mode',{room_id:room,mode,confirmed:true});if(active(room,'name'))status(updated.mode==='work'?'작업 모드 허용':'읽기 전용');}
async function loadMembers(room){let d=await api('/api/room-members?room_id='+encodeURIComponent(room));if(!active(room,'team'))return;
 let list=document.getElementById('memberList');list.replaceChildren();let select=document.getElementById('memberId');select.replaceChildren();
 for(const a of d.agents){if(!a.configured)continue;const o=document.createElement('option');o.value=a.agent_id;o.textContent=a.display_name+' · 설치 확인 (로그인 미검증)';select.append(o);}
 select.onchange=()=>{const a=d.agents.find(a=>a.agent_id===select.value);if(a)document.getElementById('memberName').value=a.display_name;};select.onchange();
 for(const m of d.members){const a=d.agents.find(a=>a.agent_id===m.agent_id);const row=document.createElement('div');row.className='member-card';const btn=document.createElement('button');btn.className='tool-item member-mention';const icon=document.createElement('span');icon.className='member-icon';icon.textContent=a?.icon||'?';const name=document.createElement('span');name.textContent=m.display_name+' · '+m.role;const state=document.createElement('small');state.textContent=a?.configured?'설치 확인 · 로그인 미검증':'미설정 / 기록만';name.append(document.createElement('br'),state);const usage=document.createElement('small');usage.textContent='오늘 기록: '+(d.usage?.[m.agent_id]?.runs??0)+'회 · 한도 미확인';name.append(document.createElement('br'),usage);btn.append(icon,name);btn.disabled=!a?.configured;btn.onclick=()=>{closeTools();addTag('@'+m.agent_id);};const remove=document.createElement('button');remove.className='tool-item';remove.textContent='제외';remove.onclick=async()=>{await api('/api/room-member-remove',{room_id:room,agent_id:m.agent_id});await loadMembers(room);};row.append(btn,remove);list.append(row);}
 if(!d.members.length)list.textContent='선택한 구성원이 없습니다.';
 document.getElementById('saveMemberBtn').disabled=!select.options.length;
}
async function saveMember(){await guarded('saveMemberBtn',async()=>{
 const room=toolRoom;const result=await api('/api/room-members',{room_id:room,agent_id:document.getElementById('memberId').value,display_name:document.getElementById('memberName').value,role:document.getElementById('memberRole').value});
 if(active(room,'team')){await loadMembers(room);status('역할 저장 완료. 접근 권한은 변경되지 않았습니다.');}
 });}
function newDocument(){doc=null;requestId='req-'+Array.from(crypto.getRandomValues(new Uint8Array(16)),x=>x.toString(16).padStart(2,'0')).join('');
 document.getElementById('docTitle').value='';document.getElementById('docMarkdown').value='';document.getElementById('docRevision').textContent='새 문서';}
async function loadDocs(room){let d=await api('/api/room-documents?room_id='+encodeURIComponent(room));if(!active(room,'docs'))return;
 let list=document.getElementById('documentList');list.replaceChildren();
 for(const m of d.documents)btnItem(list,m.title+' · v'+m.revision,()=>selectDocument(m.id).catch(e=>status(e.message,true)));
 if(!d.documents.length)list.textContent='저장된 문서가 없습니다.';}
function displayDocument(d){doc=d;document.getElementById('docTitle').value=d.title;document.getElementById('docMarkdown').value=d.markdown;document.getElementById('docRevision').textContent='버전 '+d.revision;}
async function selectDocument(id){let room=toolRoom;let d=await api('/api/room-document?room_id='+encodeURIComponent(room)+'&id='+encodeURIComponent(id));if(active(room,'docs'))displayDocument(d.document);}
async function saveDocument(){await guarded('saveDocBtn',async()=>{
 const room=toolRoom, title=document.getElementById('docTitle').value.trim(), markdown=document.getElementById('docMarkdown').value;if(!title)throw new Error('문서 제목을 입력하세요.');
 let d=doc?await api('/api/room-document',{room_id:room,id:doc.id,revision:doc.revision,title,markdown}):await api('/api/room-documents',{room_id:room,title,markdown,request_id:requestId});
 if(active(room,'docs')){displayDocument(d.document);await loadDocs(room);status('문서 저장 완료');}lastSig='';await poll();
 });}

let otpEnrollment='';
const otpDialog=document.createElement('dialog');otpDialog.className='tool-dialog';
otpDialog.innerHTML='<h2>소유자 2단계 인증</h2><p id="otpNotice"></p><div id="otpSetup" hidden><label>네이티브 창에서 받은 확인 코드<input id="otpTicket" autocomplete="off"></label><button id="otpBegin" type="button">등록 시작</button><div id="otpSeed" hidden><img id="otpQR" alt="인증 앱 등록 QR" style="max-width:200px"><p>수동 등록 키: <code id="otpManual"></code></p></div></div><label id="otpCodeLabel">인증 앱 6자리<input id="otpCode" inputmode="numeric" autocomplete="one-time-code" maxlength="6"></label><button type="button" id="otpVerify">인증</button><button type="button" id="otpLogout">이 브라우저 잠금</button><button type="button" id="otpClose">닫기</button>';
document.body.append(otpDialog);
function clearOtp(){otpEnrollment='';document.getElementById('otpQR').removeAttribute('src');document.getElementById('otpManual').textContent='';document.getElementById('otpSeed').hidden=true;document.getElementById('otpTicket').value='';document.getElementById('otpCode').value='';}
async function openOtp(){clearOtp();try{const d=await api('/api/owner-otp/status');document.getElementById('otpNotice').textContent=d.enabled?(d.verified?'인증됨. 분실·해제는 로그인한 Windows의 AILY 네이티브 창에서만 가능합니다.':'인증 앱의 6자리 코드를 입력하세요.'):'선택 기능입니다. AILY 네이티브 휴대폰 메뉴에서 등록 확인 코드를 받은 뒤 입력하세요.';document.getElementById('otpSetup').hidden=d.enabled;document.getElementById('otpCodeLabel').hidden=!d.enabled;document.getElementById('otpVerify').hidden=!d.enabled;document.getElementById('otpLogout').hidden=!d.enabled||!d.verified;document.getElementById('otpClose').hidden=d.enabled&&!d.verified;if(!otpDialog.open)otpDialog.showModal();}catch(e){alert('보안 상태 확인 실패');}}
otpDialog.addEventListener('cancel',e=>{if(document.getElementById('otpClose').hidden)e.preventDefault();});
otpDialog.addEventListener('close',clearOtp);
document.getElementById('otpBegin').onclick=async()=>{try{const d=await api('/api/owner-otp/begin',{ticket:document.getElementById('otpTicket').value});otpEnrollment=d.enrollment;document.getElementById('otpTicket').value='';document.getElementById('otpManual').textContent=d.manual_key;if(d.qr_png)document.getElementById('otpQR').src='data:image/png;base64,'+d.qr_png;document.getElementById('otpQR').hidden=!d.qr_png;document.getElementById('otpSeed').hidden=false;document.getElementById('otpCodeLabel').hidden=false;document.getElementById('otpVerify').hidden=false;}catch(e){document.getElementById('otpNotice').textContent='등록 확인 실패. 네이티브 창에서 확인 코드를 다시 받으세요.';}};
document.getElementById('otpVerify').onclick=async()=>{try{const code=document.getElementById('otpCode').value;await api(otpEnrollment?'/api/owner-otp/verify':'/api/owner-otp/login',{code,enrollment:otpEnrollment});clearOtp();otpDialog.close();location.reload();}catch(e){document.getElementById('otpNotice').textContent='인증 실패. 새 코드를 확인하고 잠시 뒤 시도하세요.';}};
document.getElementById('otpLogout').onclick=async()=>{await api('/api/owner-otp/logout',{});location.reload();};document.getElementById('otpClose').onclick=()=>otpDialog.close();
async function boot(){try{const d=await api('/api/owner-otp/status');if(d.enabled&&!d.verified){await openOtp();return;}await loadRooms();await poll();loadWorkspace().catch(()=>{});}catch(e){}}
boot();
setInterval(poll, 1500);setInterval(loadRooms,3000);
</script>
</body>
</html>
"""


GUEST_HTML = r"""<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="referrer" content="no-referrer"><title>AILY 초대 참여</title><style>
*{box-sizing:border-box}body{font:15px SUIT,-apple-system,BlinkMacSystemFont,"Malgun Gothic",sans-serif;background:#edf3f8;color:#172b43;margin:0;min-height:100dvh;display:grid;place-items:center}main{width:min(500px,100%);background:white;padding:24px;min-height:100dvh;display:flex;flex-direction:column;gap:16px}h1{font-size:24px;margin:0}p{line-height:1.6;margin:0;color:#42556e}label{display:grid;gap:8px;font-weight:700}input,textarea{font:inherit;color:inherit;border:1px solid #bdcad9;border-radius:10px;padding:12px;width:100%}button{font:inherit;font-weight:700;min-height:44px;border:0;border-radius:10px;background:#235eb3;color:white;cursor:pointer}button:disabled{opacity:.5}#feed{display:grid;gap:12px;flex:1;max-height:60dvh;overflow:auto}article{background:#f3f6fa;padding:14px;border-radius:12px;white-space:pre-wrap;overflow-wrap:anywhere}article small{display:block;color:#566d87;margin-bottom:5px}#status{color:#864149;font-size:13px;min-height:20px}#leave{background:#e9eef4;color:#274466}section{display:grid;gap:14px}section[hidden],form[hidden]{display:none}
</style></head><body><main>
<section id="login"><h1>방 초대 참여</h1><p>소유자에게 직접 받은 일회용 코드를 입력하세요. 코드를 가진 사람이 참여할 수 있으며 계정·이메일 본인 인증은 아직 적용되지 않았습니다.</p><label>초대 코드<input id="code" type="password" autocomplete="off" spellcheck="false"></label><button id="join">참여하기</button></section>
<section id="chat" hidden><h1 id="room"></h1><p id="access"></p><div id="feed" role="log" aria-live="polite"></div><form id="post" hidden><label>메시지<textarea id="content" maxlength="8000" required></textarea></label><button type="submit">메시지 보내기</button></form><button id="leave">나가기</button></section>
<div id="status" role="status" aria-live="polite"></div></main>
<script>
let token='',timer=null,canPost=false; const $=id=>document.getElementById(id);
const say=t=>$('status').textContent=t;
async function api(path,body){const r=await fetch(path,{method:body===undefined?'GET':'POST',headers:{'Content-Type':'application/json',...(token?{Authorization:'Bearer '+token}:{})},...(body===undefined?{}:{body:JSON.stringify(body)}),credentials:'omit',cache:'no-store'});const d=await r.json();if(!r.ok||!d.ok)throw Object.assign(new Error('접속할 수 없습니다. 코드와 유효 시간을 확인하세요.'),{status:r.status});return d;}
function leave(message='참여를 종료했습니다. 다시 참여하려면 소유자에게 새 코드를 요청하세요.'){token='';canPost=false;clearInterval(timer);timer=null;$('login').hidden=false;$('chat').hidden=true;$('feed').replaceChildren();$('content').value='';say(message);}
async function poll(){try{const d=await api('/api/guest/messages');if(!token)return;const feed=$('feed');feed.replaceChildren();for(const m of d.messages){const item=document.createElement('article'),meta=document.createElement('small');meta.textContent=(m.sender.startsWith('guest-')?'게스트':m.sender)+' · '+new Date(m.created*1000).toLocaleTimeString();item.append(meta,document.createTextNode(m.content));feed.append(item);}}catch(e){if([401,403,404].includes(e.status))leave('초대가 만료되었거나 회수되었습니다.');else say('연결을 다시 확인 중입니다.');}}
$('join').onclick=async()=>{const code=$('code').value.trim();if(!code)return say('초대 코드를 입력하세요.');$('join').disabled=true;try{const d=await api('/api/guest/accept',{invite_code:code});token=d.guest.access_token;canPost=d.guest.permissions.includes('post');$('code').value='';const r=await api('/api/guest/room');$('room').textContent=r.room.name;$('access').textContent=(canPost?'읽기·메시지 작성':'읽기 전용')+' · 참여 이전 대화는 표시되지 않습니다.';$('login').hidden=true;$('chat').hidden=false;$('post').hidden=!canPost;say('');await poll();timer=setInterval(poll,2000);}catch(e){token='';$('code').value='';say(e.message);}finally{$('join').disabled=false;}};
let guestComposing=false,guestSending=false;
$('content').addEventListener('compositionstart',()=>{guestComposing=true;});
$('content').addEventListener('compositionend',()=>{guestComposing=false;});
$('content').addEventListener('keydown',e=>{if(e.key!=='Enter'||e.shiftKey||e.isComposing||guestComposing||e.keyCode===229)return;e.preventDefault();if(!e.repeat&&!guestSending&&canPost&&token)$('post').requestSubmit();});
$('post').onsubmit=async e=>{e.preventDefault();if(!canPost||!token||guestComposing||guestSending)return;const draft=$('content').value,content=draft.trim();if(!content)return;const button=$('post').querySelector('button[type=submit]');guestSending=true;button.disabled=true;try{await api('/api/guest/messages',{content});if($('content').value===draft)$('content').value='';await poll();}catch(e){say(e.message);}finally{guestSending=false;button.disabled=false;}};
$('leave').onclick=()=>leave();
</script></body></html>"""


class MobileWebServer:
    """Thread-safe loopback HTTP server for mobile monitoring and control."""

    def __init__(self, chat_engine, room_id='main', host=None, port=DEFAULT_PORT, token=None):
        self.engine = chat_engine
        self.room_tools = RoomTools(chat_engine)
        self.remote_workers = RemoteWorkers(chat_engine)
        self.owner_totp=OwnerTOTP(chat_engine.db_path.parent / 'owner_totp.key')
        self.room_id = room_id
        self.host = host or '127.0.0.1'
        self.port = int(port)
        self.token = token
        self._httpd = None
        self._thread = None

    @property
    def url(self):
        return f'http://{self.host}:{self.port}/?token={self.token}'

    def _make_handler(self):
        srv = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _base_authed(self):
                parsed = urllib.parse.urlparse(self.path)
                qs = urllib.parse.parse_qs(parsed.query)
                cand = (
                    (qs.get('token') or [''])[0]
                    or self.headers.get('X-Float-Token', '')
                    or self._cookie_token()
                )
                return bool(cand) and hmac.compare_digest(cand.encode('utf-8'), srv.token.encode('utf-8'))

            def _is_authed(self):
                return self._base_authed() and (not srv.owner_totp.enabled() or srv.owner_totp.valid(self._cookie('fc_otp')))

            def _cookie_token(self):
                return self._cookie('fc_token')

            def _cookie(self,name):
                raw = self.headers.get('Cookie', '')
                for part in raw.split(';'):
                    k, _, v = part.strip().partition('=')
                    if k == name:
                        return v
                return ''

            def _reply_json(self, code, obj, cookie=None):
                data = json.dumps(obj, ensure_ascii=False).encode('utf-8')
                self.send_response(code)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.send_header('Content-Length', str(len(data)))
                self.send_header('Cache-Control', 'no-store')
                if cookie is not None:self.send_header('Set-Cookie',cookie)
                self.end_headers()
                try:
                    self.wfile.write(data)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    # Client closed its connection after the completed operation.
                    pass

            def _read_json(self,limit=262144):
                try:
                    n = int(self.headers.get('Content-Length', '0') or '0')
                except ValueError:
                    return {}
                if n <= 0 or n > limit:
                    return {}
                try:
                    return json.loads(self.rfile.read(n).decode('utf-8', errors='replace'))
                except ValueError:
                    return {}

            def _room_id(self, body=None):
                parsed = urllib.parse.urlparse(self.path)
                qs = urllib.parse.parse_qs(parsed.query)
                cand = ''
                if body and isinstance(body, dict):
                    cand = str(body.get('room_id') or '').strip()
                if not cand:
                    cand = str((qs.get('room_id') or [''])[0]).strip()
                room_id = cand or srv.room_id or 'main'
                if not srv.engine.get_room(room_id) or srv.engine.room_archived(room_id):
                    return None
                return room_id

            def _base_owner_tools(self):
                # Existing local owner token MUST be in a header, not URL/cookie alone.
                # Browser Origin, where supplied, must equal the current Host origin.
                supplied = self.headers.get('X-Float-Token', '')
                origin = self.headers.get('Origin', '')
                host = self.headers.get('Host', '')
                allowed = {f'http://{host}', f'https://{host}'}
                return bool(supplied) and hmac.compare_digest(supplied.encode('utf-8'), (srv.token or '').encode('utf-8')) and (not origin or origin in allowed)

            def _owner_tools(self):
                return self._base_owner_tools() and self._is_authed()

            def _otp_dispatch(self,path,method):
                if not self._base_owner_tools():return self._reply_json(403,{'error':'owner_header_required'})
                if method=='GET' and path=='/api/owner-otp/status':
                    return self._reply_json(200,{'ok':True,'enabled':srv.owner_totp.enabled(),'verified':self._is_authed()})
                if method!='POST' or self.headers.get('Content-Type','').split(';',1)[0].strip().lower()!='application/json':return self._reply_json(400,{'error':'invalid_json'})
                body=self._read_json()
                if not isinstance(body,dict):return self._reply_json(400,{'error':'invalid_json'})
                try:
                    if path=='/api/owner-otp/begin':
                        return self._reply_json(200,{'ok':True,**srv.owner_totp.begin(body.get('ticket'))})
                    if path=='/api/owner-otp/verify':
                        key=srv.owner_totp.verify_enrollment(body.get('enrollment'),body.get('code'))
                    elif path=='/api/owner-otp/login':
                        key=srv.owner_totp.login(body.get('code'))
                    elif path=='/api/owner-otp/logout':
                        srv.owner_totp.revoke(self._cookie('fc_otp'))
                        return self._reply_json(200,{'ok':True},'fc_otp=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0')
                    else:return self._reply_json(404,{'error':'not_found'})
                    return self._reply_json(200,{'ok':True},'fc_otp='+key+'; Path=/; HttpOnly; SameSite=Strict; Max-Age=28800')
                except AuthError as e:return self._reply_json(e.status,{'error':str(e)})
                except (OSError,ValueError,TypeError):return self._reply_json(503,{'error':'protected_storage_unavailable'})

            def _room_tools_dispatch(self, path, method, body=None):
                if not self._owner_tools():
                    return self._reply_json(403, {'error':'owner_header_required'})
                if method=='POST' and self.headers.get('Content-Type','').split(';',1)[0].strip().lower()!='application/json': return self._reply_json(400,{'error':'invalid_json'})
                body = body or {}
                qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                room = body.get('room_id') or (qs.get('room_id') or [''])[0]
                try:
                    if path=='/api/configured-agents' and method=='GET':
                        out={'agents':srv.engine.configured_agents()};status=200
                    elif path=='/api/room-archive':
                        if method=='GET':out={'rooms':srv.room_tools.archived_rooms()}
                        else:out={'room':srv.room_tools.set_archived(room,body)}
                        status=200
                    elif path == '/api/rooms' and method == 'POST':
                        out = {'room':srv.room_tools.create_room(body)}
                        status = 201
                    elif path == '/api/room-name' and method == 'POST':
                        out = {'room':srv.room_tools.rename_room(room,body)}
                        status = 200
                    elif path == '/api/workspace-name':
                        workspace = srv.room_tools.get_workspace_name() if method == 'GET' else srv.room_tools.rename_workspace(body)
                        out = {'workspace':workspace}
                        status = 200
                    elif path == '/api/remote-workers':
                        if method=='GET':out={'workers':srv.remote_workers.list(room)};status=200
                        else:out={'worker':srv.remote_workers.create(room,body)};status=201
                    elif path == '/api/remote-worker-revoke' and method=='POST':
                        out={'worker':srv.remote_workers.revoke(room,body)};status=200
                    elif path == '/api/remote-worker-delete' and method=='POST':
                        out={'worker':srv.remote_workers.delete(room,body)};status=200
                    elif path == '/api/room-invitations':
                        if method == 'GET':
                            out = {'invitations':srv.room_tools.list_invitations(room)}; status = 200
                        else:
                            out = {'invitation':srv.room_tools.create_invitation(room,body)}; status = 201
                    elif path == '/api/room-invitation-revoke' and method == 'POST':
                        out = {'invitation':srv.room_tools.revoke_invitation(room,body)}; status = 200
                    elif path == '/api/room-members':
                        if method == 'GET':
                            out = {'members':srv.room_tools.list_members(room),'agents':srv.engine.configured_agents(),'usage':srv.engine.usage_summary(room,1)}
                            status = 200
                        else:
                            out = {'member':srv.room_tools.assign_member(room,body)}
                            status = 200
                    elif path == '/api/room-pin':
                        srv.room_tools.list_members(room)
                        if method=='POST':
                            if type(body.get('pinned')) is not bool:return self._reply_json(400,{'error':'invalid_pin'})
                            srv.engine.set_setting(room,'pinned','1' if body['pinned'] else '0')
                        out={'pinned':srv.engine.room_pinned(room)};status=200
                    elif path == '/api/room-auth-modes':
                        if not room or not srv.engine.get_room(room) or srv.engine.room_archived(room):return self._reply_json(404,{'error':'room_not_found'})
                        if method=='POST':
                            aid=body.get('agent_id');mode=body.get('mode')
                            if aid not in AUTH_MODE_PROVIDERS or mode not in ('subscription','api') or (mode=='api' and body.get('confirmed') is not True):return self._reply_json(400,{'error':'invalid_auth_mode'})
                            srv.engine.set_auth_mode(room,aid,mode)
                        out={'modes':srv.engine.get_auth_modes(room)};status=200
                    elif path == '/api/room-models':
                        srv.room_tools.list_members(room)
                        agents=[a for a in srv.engine.configured_agents() if a['configured']]
                        if method=='POST':
                            aid=body.get('agent_id');model=body.get('model')
                            if not any(a['agent_id']==aid for a in agents) or model not in AGENT_MODEL_PRESETS.get(aid,[]):return self._reply_json(400,{'error':'invalid_model'})
                            srv.engine.set_agent_model(room,aid,model)
                        models=srv.engine.get_agent_models(room)
                        out={'agents':[dict(a,current=models[a['agent_id']],presets=AGENT_MODEL_PRESETS[a['agent_id']]) for a in agents]};status=200
                    elif path == '/api/room-mode':
                        srv.room_tools.list_members(room)
                        if method=='POST':
                            mode=body.get('mode')
                            if mode not in ('work','read-only') or body.get('confirmed') is not True: return self._reply_json(400,{'error':'confirmation_required'})
                            srv.engine.set_setting(room,'exec_mode',mode)
                        out={'mode':srv.engine.get_setting(room,'exec_mode','read-only')};status=200
                    elif path == '/api/room-member-remove' and method=='POST':
                        out={'member':srv.room_tools.remove_member(room,body.get('agent_id',''))}; status=200
                    elif path == '/api/room-attachment':
                        if method=='GET':out={'attachment':srv.room_tools.get_attachment(room,(qs.get('id') or [''])[0])};status=200
                        else:out={'attachment':srv.room_tools.upload_attachment(room,body)};status=201
                    elif path == '/api/room-documents':
                        if method == 'GET':
                            out = {'documents':srv.room_tools.list_documents(room)}
                            status = 200
                        else:
                            document, created = srv.room_tools.create_document(room,body)
                            out = {'document':document,'created':created}
                            status = 201 if created else 200
                    elif path == '/api/room-document':
                        if method == 'GET':
                            out = {'document':srv.room_tools.get_document(room,(qs.get('id') or [''])[0])}
                        else:
                            out = {'document':srv.room_tools.update_document(room,body)}
                        status = 200
                    else:
                        return self._reply_json(404,{'error':'not_found'})
                except RoomToolError as exc:
                    return self._reply_json(exc.code,{'error':exc.message})
                except (sqlite3.Error, OSError):
                    return self._reply_json(500,{'error':'room_tools_storage_error'})
                return self._reply_json(status,{'ok':True,**out})

            def _worker_dispatch(self,path):
                if self.headers.get('Content-Type','').split(';',1)[0].strip().lower()!='application/json':
                    return self._reply_json(400,{'error':'invalid_json'})
                body=self._read_json(65536)
                origin=self.headers.get('Origin','')
                if origin:return self._reply_json(403,{'error':'native_worker_only'})
                if not isinstance(body,dict):return self._reply_json(400,{'error':'invalid_json'})
                auth=self.headers.get('Authorization','')
                token=auth[7:].strip() if auth.startswith('Bearer ') else ''
                try:
                    if path=='/api/remote-worker/pair':out=srv.remote_workers.pair(body)
                    elif path=='/api/remote-worker/pull':out=srv.remote_workers.pull(token,body)
                    elif path=='/api/remote-worker/complete':out=srv.remote_workers.complete(token,body)
                    else:return self._reply_json(404,{'error':'not_found'})
                except RoomToolError as exc:return self._reply_json(exc.code,{'error':exc.message})
                except (sqlite3.Error,OSError):return self._reply_json(500,{'error':'worker_storage_error'})
                return self._reply_json(200,{'ok':True,**out})

            def _guest_dispatch(self,path,method):
                # Isolated guest routes. No owner cookie or external-agent token accepted.
                origin=self.headers.get('Origin',''); host=self.headers.get('Host','')
                if origin and origin not in (f'http://{host}',f'https://{host}'):
                    return self._reply_json(403,{'error':'origin_forbidden'})
                body=self._read_json() if method=='POST' else {}
                if not isinstance(body,dict): return self._reply_json(400,{'error':'invalid_json'})
                auth=self.headers.get('Authorization','')
                token=auth[7:].strip() if auth.startswith('Bearer ') else ''
                try:
                    if path=='/api/guest/accept' and method=='POST':
                        out={'guest':srv.room_tools.accept_invitation(body)}; status=200
                    elif path=='/api/guest/room' and method=='GET':
                        out={'room':srv.room_tools.guest_room(token)}; status=200
                    elif path=='/api/guest/messages' and method=='GET':
                        out={'messages':srv.room_tools.guest_messages(token)}; status=200
                    elif path=='/api/guest/messages' and method=='POST':
                        out={'message':srv.room_tools.guest_post(token,body)}; status=201
                    else: return self._reply_json(404,{'error':'not_found'})
                except RoomToolError as exc: return self._reply_json(exc.code,{'error':exc.message})
                except (sqlite3.Error,OSError): return self._reply_json(500,{'error':'guest_storage_error'})
                return self._reply_json(status,{'ok':True,**out})

            def do_GET(self):
                path = urllib.parse.urlparse(self.path).path
                if path == '/guest':
                    body=GUEST_HTML.encode('utf-8')
                    self.send_response(200)
                    self.send_header('Content-Type','text/html; charset=utf-8')
                    self.send_header('Content-Length',str(len(body)))
                    self.send_header('Cache-Control','no-store')
                    self.send_header('Referrer-Policy','no-referrer')
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if path.startswith('/api/guest/'):
                    return self._guest_dispatch(path,'GET')
                if path.startswith('/api/owner-otp/'):return self._otp_dispatch(path,'GET')
                if not self._is_authed() and not (path=='/' and self._base_authed()):
                    return self._reply_json(401, {'error': 'unauthorized'})
                path = urllib.parse.urlparse(self.path).path
                if path in ('/api/remote-workers','/api/configured-agents','/api/room-archive','/api/room-pin','/api/room-models','/api/room-auth-modes','/api/room-attachment','/api/room-mode','/api/room-invitations','/api/workspace-name','/api/room-members','/api/room-documents','/api/room-document'):
                    return self._room_tools_dispatch(path,'GET')
                if path == '/':
                    body = MOBILE_HTML.encode('utf-8')
                    self.send_response(200)
                    self.send_header('Content-Type', 'text/html; charset=utf-8')
                    self.send_header('Content-Length', str(len(body)))
                    self.send_header('Set-Cookie', f'fc_token={srv.token}; Path=/; HttpOnly; SameSite=Lax')
                    self.send_header('Cache-Control', 'no-store')
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if path == '/api/rooms':
                    counts=srv.engine.unread_counts()
                    rooms = [
                        {'id': r['id'], 'name': r.get('name') or r['id'], 'workdir': r.get('workdir') or '', 'unread':counts.get(r['id'],0),'pinned':srv.engine.room_pinned(r['id'])}
                        for r in srv.engine.get_rooms()
                    ]
                    rooms.sort(key=lambda r: (not r['pinned'],r['id'] != 'main', r['name'], r['id']))
                    return self._reply_json(200, {'ok': True, 'rooms': rooms})
                if path == '/api/message-session':
                    if not self._owner_tools():return self._reply_json(403, {'error':'owner_header_required'})
                    room_id = self._room_id()
                    qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                    msg_id = (qs.get('message_id') or [''])[0]
                    if not room_id or not msg_id or not qs.get('room_id'):
                        return self._reply_json(404, {'error':'session_not_found'})
                    msg = srv.engine.get_message(msg_id)
                    ref = message_session_ref(msg)
                    if not ref or msg.get('room_id') != room_id:
                        return self._reply_json(404, {'error':'session_not_found'})
                    return self._reply_json(200, {'ok':True, **ref})
                if path == '/api/messages':
                    room_id = self._room_id()
                    if not room_id:
                        return self._reply_json(404, {'error': 'room_not_found'})
                    msgs = srv.engine.list_messages(room_id, limit=80)
                    if self._owner_tools():
                        for msg in msgs:
                            ref = message_session_ref(msg)
                            if ref:msg['session_ref'] = ref
                    return self._reply_json(200, {'ok': True, 'room_id': room_id, 'messages': msgs})
                if path == '/api/health':
                    return self._reply_json(200, {'ok': True, 'host': srv.host, 'port': srv.port})
                return self._reply_json(404, {'error': 'not found'})

            def do_POST(self):
                path = urllib.parse.urlparse(self.path).path
                if path.startswith('/api/remote-worker/'):return self._worker_dispatch(path)
                if path.startswith('/api/guest/'):
                    return self._guest_dispatch(path,'POST')
                if path.startswith('/api/owner-otp/'):return self._otp_dispatch(path,'POST')
                if not self._is_authed():
                    return self._reply_json(401, {'error': 'unauthorized'})
                path = urllib.parse.urlparse(self.path).path
                body = self._read_json(14_500_000 if path=='/api/room-attachment' else 262144)
                if path in ('/api/remote-workers','/api/remote-worker-revoke','/api/remote-worker-delete','/api/configured-agents','/api/room-archive','/api/room-pin','/api/room-models','/api/room-auth-modes','/api/room-attachment','/api/room-mode','/api/room-member-remove','/api/room-invitations','/api/room-invitation-revoke','/api/rooms','/api/room-name','/api/workspace-name','/api/room-members','/api/room-documents','/api/room-document'):
                    if not isinstance(body,dict):
                        return self._reply_json(400,{'error':'invalid_json'})
                    return self._room_tools_dispatch(path,'POST',body)
                if path in ('/api/send','/api/stop','/api/checkin','/api/post','/api/room-read'):
                    if not self._owner_tools(): return self._reply_json(403,{'error':'owner_header_required'})
                    if self.headers.get('Content-Type','').split(';',1)[0].strip().lower()!='application/json' or not isinstance(body,dict): return self._reply_json(400,{'error':'invalid_json'})
                if path=='/api/room-read':
                    try: count=srv.engine.mark_room_read(body.get('room_id'),body.get('message_ids'))
                    except ValueError:return self._reply_json(400,{'error':'invalid_read_ack'})
                    return self._reply_json(200,{'ok':True,'unread':count})
                room_id = self._room_id(body)
                if path in ('/api/send', '/api/stop', '/api/checkin', '/api/post') and not room_id:
                    return self._reply_json(404, {'error': 'room_not_found'})
                if path == '/api/send':
                    txt = str(body.get('text') or '').strip()
                    if not txt:
                        return self._reply_json(400, {'error': 'empty text'})
                    try:
                        remote=srv.remote_workers.owner_mention(room_id,txt)
                    except RoomToolError as exc:return self._reply_json(exc.code,{'error':exc.message})
                    if remote:return self._reply_json(202,{'ok':True,'room_id':room_id,'remote_job':remote})
                    cid = srv.engine.enqueue_command(room_id, 'send', txt)
                    if cid is None:return self._reply_json(409,{'error':'room_archived'})
                    return self._reply_json(200, {'ok': True, 'id': cid, 'room_id': room_id})
                if path == '/api/stop':
                    srv.remote_workers.cancel_room(room_id)
                    cid = srv.engine.enqueue_command(room_id, 'stop_all', '')
                    return self._reply_json(200, {'ok': True, 'id': cid, 'room_id': room_id})
                if path == '/api/checkin':
                    cid = srv.engine.enqueue_command(room_id, 'checkin', '')
                    return self._reply_json(200, {'ok': True, 'id': cid, 'room_id': room_id})
                if path == '/api/post':
                    # External monitor/cron proactive alert push
                    sender = 'system'
                    content = str(body.get('content') or '').strip()
                    if not content:
                        return self._reply_json(400, {'error': 'empty content'})
                    m = srv.engine.add_message(room_id, sender, 'system', content, status='done')
                    return self._reply_json(200, {'ok': True, 'message_id': m['id'], 'room_id': room_id})
                return self._reply_json(404, {'error': 'not found'})

        return Handler

    def start(self):
        if self._httpd is not None:
            return True
        if not CONFIG['enable_mobile']:
            raise ValueError('모바일 웹 서버 설정 안 됨')
        if self.host != '127.0.0.1':
            raise ValueError('모바일 웹 서버는 127.0.0.1에서만 실행할 수 있습니다.')
        self.token = self.token or get_or_create_mobile_token()
        self._httpd = ThreadingHTTPServer((self.host, self.port), self._make_handler())
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        return True

    def stop(self):
        if self._httpd is not None:
            try:
                self._httpd.shutdown()
                self._httpd.server_close()
            except OSError:
                pass
            self._httpd = None
