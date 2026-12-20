(function () {
  const $ = (id) => document.getElementById(id);
  let S = null;

  const fmt = (ms) => {
    if (ms === null || ms === undefined) return "--:--";
    const s = Math.max(0, ms / 1000);
    const m = Math.floor(s / 60);
    const r = Math.floor(s % 60);
    return String(m).padStart(2, "0") + ":" + String(r).padStart(2, "0");
  };

  async function post(url, body) {
    try {
      const r = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body || {}),
      });
      return await r.json();
    } catch (e) {
      return { ok: false, msg: String(e) };
    }
  }

  async function tick() {
    try {
      const r = await fetch("/api/state", { cache: "no-store" });
      S = await r.json();
    } catch (e) {
      $("connText").textContent = "后台未响应";
      return;
    }
    render();
  }

  function render() {
    const s = S;
    if (!s) return;
    // 连接
    const conn = s.conn || {};
    const pill = $("connPill");
    pill.className = "pill " + (conn.connected ? "on" : "off");
    $("connText").textContent = conn.connected ? "已连接" : "未连接";

    // 设置回填
    if (document.activeElement !== $("inName")) $("inName").value = (s.settings && s.settings.name) || "";
    if (document.activeElement !== $("inServer")) $("inServer").value = (s.settings && s.settings.server) || "";
    const ls = s.local_server || {};
    if (ls.running && ls.urls && ls.urls.length) {
      $("lanHint").textContent = ls.urls[0];
      $("localSrvHint").hidden = false;
      $("localSrvHint").textContent = "本机内置服务器：" + ls.urls.join("  ·  ");
    } else {
      $("localSrvHint").hidden = !!ls.running;
      if (ls.err) { $("localSrvHint").hidden = false; $("localSrvHint").textContent = ls.err; }
    }

    const inRoom = !!(s.room && s.room.code);
    $("joinBox").hidden = inRoom;
    $("roomBox").hidden = !inRoom;
    $("listenCard").hidden = !inRoom;
    if (!inRoom) {
      $("roomHint").textContent = "创建房间，或输入朋友的房间码";
      return;
    }
    $("roomCode").textContent = s.room.code;
    $("roomHint").textContent = conn.connected ? "已连接 · " + (conn.rtt_ms || 0) + "ms" : (conn.err || "正在连接服务器…");

    // 成员
    const mem = $("members");
    mem.innerHTML = "";
    (s.room.members || []).forEach((m) => {
      const el = document.createElement("span");
      el.className = "chip" + (m.me ? " me" : "");
      let extra = "";
      if (!m.me && m.state) {
        if (m.state.playing && typeof m.state.drift_ms === "number") {
          const d = Math.abs(m.state.drift_ms);
          extra = d <= (s.threshold_ms || 350) ? " · 已对齐" : " · 差 " + (m.state.drift_ms / 1000).toFixed(2) + "s";
        } else if (!m.state.playing) {
          extra = " · 没在播";
        }
      }
      el.textContent = m.name + (m.me ? "（我）" : "") + extra;
      mem.appendChild(el);
    });

    // 一起听
    const n = s.now;
    $("btnPause").textContent = n && n.paused ? "继续全员" : "暂停全员";
    $("btnAuto").classList.toggle("on", !!s.auto_align);
    $("btnAuto").textContent = s.auto_align ? "自动对齐：开" : "自动对齐：关";
    $("note").textContent = s.note || "";

    if (!n) {
      $("nowEmpty").hidden = false;
      $("nowBody").hidden = true;
      $("byText").textContent = "";
      return;
    }
    $("nowEmpty").hidden = true;
    $("nowBody").hidden = false;

    $("byText").textContent = n.by === s.me.cid ? "你点的歌" : "由 " + (n.by_name || "听友") + " 点歌";
    $("songTitle").textContent = n.title || "（未知歌曲）";
    $("songArtist").textContent = n.artist || "";
    let st = "";
    if (n.paused) st = "已暂停";
    else st = n.my_playing ? "我这台：汽水音乐正在播放" : "我这台：汽水还没开始出声…";
    $("nowState").textContent = st;

    const dur = n.duration_ms || 0;
    const pos = n.pos_ms || 0;
    const my = (s.local_pos_ms === null || s.local_pos_ms === undefined) ? 0 : s.local_pos_ms;
    $("roomFill").style.width = (dur ? Math.min(100, (pos / dur) * 100) : 0) + "%";
    $("myFill").style.width = (dur ? Math.min(100, (my / dur) * 100) : 0) + "%";
    $("roomPos").textContent = fmt(pos) + (dur ? " / " + fmt(dur) : "");
    $("myPos").textContent = fmt(my);

    const dn = $("driftNum");
    if (typeof s.drift_ms === "number") {
      const d = s.drift_ms;
      dn.textContent = (d >= 0 ? "+" : "") + (d / 1000).toFixed(2) + "s";
      const th = s.threshold_ms || 350;
      dn.className = "driftnum " + (Math.abs(d) <= th ? "ok" : (Math.abs(d) <= 1500 ? "warn" : "bad"));
      $("driftLabel").textContent = Math.abs(d) <= th ? "已对齐" : (d > 0 ? "我比房间快（会自动微暂停追上）" : "我比房间慢");
    } else {
      dn.textContent = "—";
      dn.className = "driftnum";
      $("driftLabel").textContent = "我和房间的进度差";
    }
  }

  // ---------------- 事件
  $("btnCreate").onclick = async () => {
    $("joinMsg").textContent = "";
    const r = await post("/api/join", { new: true, name: $("inName").value });
    if (!r.ok) $("joinMsg").textContent = r.msg || "创建失败";
    tick();
  };
  $("btnJoin").onclick = async () => {
    $("joinMsg").textContent = "";
    const r = await post("/api/join", { room: $("inRoom").value, name: $("inName").value });
    if (!r.ok) $("joinMsg").textContent = r.msg || "加入失败";
    tick();
  };
  $("btnLeave").onclick = async () => { await post("/api/leave"); tick(); };
  $("btnSaveServer").onclick = async () => {
    await post("/api/settings", { server: $("inServer").value.trim() });
    tick();
  };
  $("btnCopy").onclick = async () => {
    if (!S || !S.room || !S.room.code) return;
    const ls = S.local_server || {};
    const srv = (S.conn && S.conn.server) || "";
    let txt = "来一起听！打开同频听 → 加入房间码 " + S.room.code;
    if (ls.running && ls.urls && ls.urls.length) txt += "，服务器地址填 " + ls.urls[0];
    else if (srv) txt += "，服务器地址填 " + srv;
    try { await navigator.clipboard.writeText(txt); $("roomHint").textContent = "邀请已复制"; }
    catch (e) { prompt("复制这段发给朋友：", txt); }
  };
  $("btnPick").onclick = async () => {
    const text = $("inPick").value.trim();
    if (!text) { $("pickMsg").textContent = "先把汽水音乐的分享链接粘贴进来"; return; }
    $("pickMsg").textContent = "正在解析链接…";
    const r = await post("/api/pick", { text });
    if (r.ok) { $("pickMsg").textContent = ""; $("inPick").value = ""; }
    else $("pickMsg").textContent = r.msg || "点歌失败";
    tick();
  };
  $("inPick").addEventListener("keydown", (e) => { if (e.key === "Enter") $("btnPick").click(); });
  $("btnPause").onclick = async () => { await post("/api/toggle_pause"); tick(); };
  $("btnAlign").onclick = async () => { await post("/api/align"); tick(); };
  $("btnAuto").onclick = async () => {
    if (!S) return;
    await post("/api/settings", { auto_align: !S.auto_align });
    tick();
  };

  tick();
  setInterval(tick, 400);
})();