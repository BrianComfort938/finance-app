(function () {
  "use strict";

  // Every mission has its own chart of accounts (docs/accounts.js). These read
  // through the `mission` variable, so switching mission switches the list.
  const ACCOUNTS = window.WORKINGFUND_ACCOUNTS || {};
  const chart = (m) => ACCOUNTS[m || mission] || ACCOUNTS.east || { codes: {}, series: {} };
  const acctCodes = (m) => chart(m).codes || {};
  const acctOrder = (m) => Object.keys(acctCodes(m)).sort();
  const acctSeries = (m) => chart(m).series || {};
  // A name always starts with its "SERIES-ACCOUNT" number; the code column
  // already shows that number for missions whose code is the number, so don't
  // print it twice.
  const acctLabel = (code, name) =>
    (name && code && name.indexOf(code + " ") === 0) ? name.slice(code.length + 1) : (name || "");
  // A code from another mission's chart still needs a readable name.
  function acctName(code, m) {
    if (!code) return "";
    const own = acctCodes(m)[code];
    if (own !== undefined) return own;
    for (const k in ACCOUNTS) {
      const hit = (ACCOUNTS[k].codes || {})[code];
      if (hit !== undefined) return hit;
    }
    return "";
  }
  // Presets and history are shared across missions but codes are not, so match
  // on the GL number in the name: East "02" and South "400-5930" are the same
  // account. Returns "" when this mission has no equivalent.
  function translateCode(code, m) {
    if (!code) return "";
    if (acctCodes(m)[code] !== undefined) return code;
    const gl = (acctName(code, m) || "").split(" ")[0];
    if (!gl || gl.indexOf("-") === -1) return "";
    const codes = acctCodes(m);
    for (const c in codes) {
      if (codes[c].indexOf(gl + " ") === 0) return c;
    }
    return "";
  }

  // Every account code has its own colour, the same in every mission. Neighbouring codes get distant hues,
  // and each is darkened until white text reads well on it.
  const colors = {};
  function accountColor(code) {
    if (colors[code]) return colors[code];
    const all = [...new Set([].concat(...Object.values(ACCOUNTS).map((a) => Object.keys(a.codes || {}))))].sort();
    const i = Math.max(all.indexOf(code), 0), hue = Math.round(i * 137.5) % 360, sat = i % 2 ? 48 : 78;
    let light = 46, rgb;
    const channel = (n) => {
      const k = (n + hue / 30) % 12, l = light / 100;
      return l - (sat / 100) * Math.min(l, 1 - l) * Math.max(-1, Math.min(k - 3, 9 - k, 1));
    };
    const lin = (v) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4);
    do { light -= 1; rgb = [0, 8, 4].map(channel); }
    while (1.05 / (0.2126 * lin(rgb[0]) + 0.7152 * lin(rgb[1]) + 0.0722 * lin(rgb[2]) + 0.05) < 5);
    return (colors[code] = "#" + rgb.map((v) => Math.round(v * 255).toString(16).padStart(2, "0")).join(""));
  }
  const codeHtml = (code) => `<span class="code" style="background:${code ? accountColor(code) : "#59636e"}">${escapeHtml(code || "--")}</span>`;

  const cfg = window.WORKINGFUND_CONFIG || {};
  const CURRENCY = cfg.CURRENCY || "XOF";
  const MISSION_NAMES = { east: "East", south: "South", north: "North" };
  const MISSIONS = Object.keys(MISSION_NAMES);
  const titleCase = (m) => MISSION_NAMES[m] || "";
  const SECOND_RECEIPT = { wave: "Wave receipt", orange: "Orange receipt" };
  const METHOD_LABELS = { cash: "Cash", wave: "Wave", orange: "Orange Money" };

  const PRESETS_VERSION = "2";
  const DEFAULT_PRESETS = [
    { id: "p_sacred",  label: "Return of sacred funds",      accountCode: "02", description: "", amount: 0, method: "cash" },
    { id: "p_prepaid", label: "Prepaid power meter recharge", accountCode: "03", description: "", amount: 0, method: "wave" },
    { id: "p_power",   label: "Power bill",                 accountCode: "03", description: "", amount: 0, method: "wave" }
  ];
  const RETIRED_PRESET_IDS = ["p_zhealth", "p_ztravel"];

  const ZONES = window.WORKINGFUND_ZONES || [];

  const $ = (id) => document.getElementById(id);
  const groupDigits = (s) => String(s).replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  localStorage.removeItem("workingfund_api_base");
  const apiBase = () => (cfg.API_BASE_URL || "").replace(/\/$/, "");

  let amountSign = 1;
  let amountDigits = "";
  let method = "";
  let selectedAccount = "";
  let receiptImage = "";
  let secondImage = "";
  let zoneFund = null;
  let zoneFundPdf = "";
  let zoneAttachState = "";
  let signature = null;
  let signatureIsDefault = false;
  let secondSignature = null;
  let openSignaturePad = function () {};
  let mission = "";
  let saving = false;
  let lastPosition = null;
  let geoWatchId = null;

  const HISTORY_KEY = "workingfund_history";
  const HISTORY_CAP = 100;

  const balanceKey = (m) => "workingfund_wave_balance_" + (m || mission);
  const outboxKey  = (m) => "workingfund_outbox_" + (m || mission);
  const recentKey  = (m) => "workingfund_recent_" + (m || mission);

  // No default mission: a phone that has never chosen one must choose before it
  // can save. Defaulting to East silently filed other missions' transactions there.
  function currentMission() {
    const saved = localStorage.getItem("workingfund_mission");
    return MISSIONS.indexOf(saved) !== -1 ? saved : "";
  }
  function wireMission() {
    $("missionSelect").addEventListener("change", (e) => {
      if (saving) { toast("Wait until it has saved", "err"); e.target.value = mission; return; }
      setMission(e.target.value);
    });
    // The mission is remembered per phone, so a tab left open (or restored from
    // the background) must follow a switch made in another tab, not keep posting
    // to the mission it had when it was opened.
    const adoptSaved = () => {
      const saved = currentMission();
      if (!saved || saved === mission || saving) return;
      setMission(saved);
      toast("Now saving to " + titleCase(saved) + ", changed in another tab", "ok");
    };
    window.addEventListener("storage", (e) => { if (e.key === "workingfund_mission") adoptSaved(); });
    document.addEventListener("visibilitychange", () => { if (!document.hidden) adoptSaved(); });
  }
  function renderSubmitLabel() {
    $("submitBtn").textContent = mission ? "Save to " + titleCase(mission) : "Save";
  }
  function setMission(m) {
    if (MISSIONS.indexOf(m) === -1) m = "";
    mission = m;
    if (m) localStorage.setItem("workingfund_mission", m);
    $("missionSelect").value = m;
    const tag = titleCase(m);
    $("waveMissionTag").textContent = tag;
    $("recentMissionTag").textContent = tag;
    if (m) clearError("missionField");
    renderSubmitLabel();
    // Each mission has its own chart of accounts, so the picker and whatever is
    // already selected both have to follow the switch.
    buildAccountCombo();
    setAccount(translateCode(selectedAccount));
    buildPresetAccountSelect();
    renderPresets();
    loadWaveBalance();
    renderOutbox();
    renderRecent();
  }

  function accountRowHtml(code) {
    const m = /^(\d{3}-\d+) (.*)$/.exec(acctCodes()[code]) || ["", "", acctCodes()[code]];
    return `<button type="button" class="combo-opt" role="option" data-code="${escapeHtml(code)}">${codeHtml(code)}` +
      `<span class="c-text"><span class="c-name">${escapeHtml(m[2])}</span><span class="c-number">${escapeHtml(m[1])}</span></span></button>`;
  }
  function buildAccountCombo() { filterAccounts(""); }
  // The accounts used lately come first, so the usual one is a single tap.
  function recentAccounts() {
    const codes = loadHistory().map((e) => translateCode(e.accountCode)).filter(Boolean);
    return codes.filter((c, i) => codes.indexOf(c) === i).slice(0, 4);
  }
  function filterAccounts(q) {
    q = (q || "").trim().toLowerCase();
    let html, found = true;
    if (!q) {
      const recent = recentAccounts();
      html = (recent.length ? `<div class="list-head">Recent</div>` + recent.map(accountRowHtml).join("") + `<div class="list-head">All</div>` : "") +
        acctOrder().map(accountRowHtml).join("");
    } else {
      const codes = acctOrder().filter((c) => c.indexOf(q) !== -1 || acctCodes()[c].toLowerCase().indexOf(q) !== -1);
      codes.sort((a, b) => (b === q) - (a === q));       // the exact code first
      html = codes.map(accountRowHtml).join(""); found = codes.length > 0;
    }
    $("accountList").innerHTML = html;
    $("accountEmpty").classList.toggle("hidden", found);
    $("accountList").scrollTop = 0;
  }
  function setAccount(code) {
    selectedAccount = code || "";
    const label = $("accountTriggerLabel");
    if (!code) {
      label.textContent = "";
      $("accountField").classList.remove("filled");
      return;
    }
    const name = acctName(code);
    $("accountField").classList.add("filled");
    label.innerHTML = codeHtml(code) + `<span class="c-name">${escapeHtml(name.replace(/^\d{3}-\d+ /, ""))}</span>`;
    clearError("accountField");
  }
  // The picker covers what the keyboard leaves free, so nothing behind it has to scroll.
  function fitPicker() {
    const v = window.visualViewport, p = $("accountPanel");
    if (!v || p.classList.contains("hidden")) return;
    p.style.top = v.offsetTop + "px"; p.style.height = v.height + "px";
  }
  function openCombo() {
    $("accountPanel").classList.remove("hidden");
    $("accountTrigger").setAttribute("aria-expanded", "true");
    $("accountFilter").value = "";
    filterAccounts("");
    setKeys("numeric");
    $("accountPanel").focus({ preventScroll: true });      // not the search box: the keyboard stays away until it is tapped
    fitPicker();
  }
  function closeCombo() {
    $("accountPanel").classList.add("hidden");
    $("accountTrigger").setAttribute("aria-expanded", "false");
  }
  function setKeys(mode) {
    $("accountFilter").inputMode = mode;
    $("accountKeys").textContent = mode === "numeric" ? "ABC" : "123";
  }
  function pickAccount(code) { setAccount(code); closeCombo(); goTo(method ? "submitBtn" : "method"); }
  function wireAccountCombo() {
    buildAccountCombo();
    $("accountTrigger").addEventListener("click", openCombo);
    $("accountCancel").addEventListener("click", () => { closeCombo(); goTo("accountTrigger"); });
    $("accountList").addEventListener("click", (e) => {
      const row = e.target.closest(".combo-opt");
      if (row) pickAccount(row.dataset.code);
    });
    $("accountKeys").addEventListener("click", () => {
      const box = $("accountFilter");
      setKeys(box.inputMode === "numeric" ? "text" : "numeric");
      box.blur(); box.focus({ preventScroll: true });       // phones only change keyboards on a new focus
    });
    $("accountPanel").addEventListener("keydown", (e) => {   // with a real keyboard, just start typing
      if (e.key === "Escape") { closeCombo(); goTo("accountTrigger"); }
      else if (e.target === $("accountPanel") && /^[\w]$/.test(e.key)) $("accountFilter").focus({ preventScroll: true });
    });
    $("accountFilter").addEventListener("input", (e) => filterAccounts(e.target.value));
    $("accountFilter").addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        if (!e.target.value.trim()) { closeCombo(); goTo("method"); return; }
        const first = $("accountList").querySelector(".combo-opt");
        if (first) pickAccount(first.dataset.code);
      }
    });
    if (window.visualViewport) ["resize", "scroll"].forEach((t) => window.visualViewport.addEventListener(t, fitPicker));
  }

  // Enter always moves on: beneficiary, description, amount, account, method, save.
  // An account or method that is already chosen (by a preset, say) is skipped.
  function goTo(id) {
    if (id === "account") { if (!selectedAccount) { openCombo(); return; } id = "method"; }
    if (id === "method" && method) id = "submitBtn";
    const el = id === "method" ? document.querySelector("#methodRow .seg") : $(id);
    el.focus({ preventScroll: true });
    if (el.select) el.select();
  }
  function goToFirstEmpty() {
    if (!$("beneficiary").value.trim()) goTo("beneficiary");
    else if (!amountDigits) goTo("amount");
    else goTo("account");
  }
  function wireEnter() {
    const next = { beneficiary: "description", description: "amount", amount: "account" };
    $("txForm").addEventListener("keydown", (e) => {
      if (e.key !== "Enter" || e.defaultPrevented || e.isComposing || !next[e.target.id]) return;
      e.preventDefault();
      goTo(next[e.target.id]);
    });
    // iPhone number pads have no Enter key
    $("amountNext").addEventListener("pointerdown", (e) => e.preventDefault());
    $("amountNext").addEventListener("click", () => goTo("account"));
    $("waveInput").addEventListener("keydown", (e) => { if (e.key === "Enter") $("saveWaveBtn").click(); });
    document.querySelectorAll(".preset-form").forEach((form) => {
      const inputs = [...form.querySelectorAll("input, select")];
      inputs.forEach((el, i) => {
        el.setAttribute("enterkeyhint", "next");
        el.addEventListener("keydown", (e) => {
          if (e.key !== "Enter" || e.isComposing) return;
          e.preventDefault();
          (inputs[i + 1] || form.parentElement.querySelector(".photo-actions .btn, .btn.primary")).focus();
        });
      });
    });
  }

  function renderAmount() {
    const n = amountDigits ? parseInt(amountDigits, 10) : 0;
    if (n) clearError("amountField");
    const btn = $("signBtn");
    btn.textContent = amountSign < 0 ? "−" : "+";
    btn.classList.toggle("neg", amountSign < 0);
  }
  function setAmount(value) {
    const v = parseInt(value, 10);
    if (isNaN(v) || v === 0) { amountDigits = ""; $("amount").value = ""; amountSign = 1; }
    else { amountSign = v < 0 ? -1 : 1; amountDigits = String(Math.abs(v)); $("amount").value = groupDigits(amountDigits); }
    renderAmount();
  }
  function wireAmount() {
    const input = $("amount");
    input.addEventListener("input", () => {
      amountDigits = input.value.replace(/\D/g, "");
      input.value = amountDigits ? groupDigits(amountDigits) : "";
      renderAmount();
    });
    $("signBtn").addEventListener("click", () => { amountSign = -amountSign; renderAmount(); });
  }
  const amountValue = () => (amountDigits ? amountSign * parseInt(amountDigits, 10) : 0);

  function selectMethod(m) {
    method = m;
    clearError("methodField");
    document.querySelectorAll("#methodRow .seg").forEach((x) =>
      x.setAttribute("aria-pressed", String(x.dataset.method === m)));
    const label = SECOND_RECEIPT[m];
    $("secondReceiptField").classList.toggle("hidden", !label);
    $("photosRow").classList.toggle("two", !!label);
    if (label) $("secondReceiptLabel").textContent = label;
  }
  function wireMethods() {
    document.querySelectorAll("#methodRow .seg").forEach((b) =>
      b.addEventListener("click", () => { selectMethod(b.dataset.method); goTo("submitBtn"); }));
  }

  function loadPresets() {
    const ver = localStorage.getItem("workingfund_presets_version");
    const raw = localStorage.getItem("workingfund_presets");
    if (raw == null || ver !== PRESETS_VERSION) { savePresets(DEFAULT_PRESETS); return DEFAULT_PRESETS.slice(); }
    try { return JSON.parse(raw); } catch (_) { return DEFAULT_PRESETS.slice(); }
  }
  function savePresets(arr) {
    localStorage.setItem("workingfund_presets", JSON.stringify(arr));
    localStorage.setItem("workingfund_presets_version", PRESETS_VERSION);
  }

  // On the form: the preset used last, and a button for all of them.
  const LAST_PRESET = "workingfund_last_preset";
  function renderPresets() {
    const presets = loadPresets(), last = presets.find((p) => p.id === localStorage.getItem(LAST_PRESET)) || presets[0];
    const row = $("presetsRow");
    row.innerHTML = (last ? `<button type="button" class="preset" id="lastPreset"><span>${escapeHtml(last.label)}</span></button>` : "") +
      `<button type="button" class="preset" id="allPresets">All presets</button>`;
    if (last) $("lastPreset").addEventListener("click", () => applyPreset(last));
    $("allPresets").addEventListener("click", openPresetScreen);
  }
  function openPresetScreen() {
    renderPresetManageList();
    $("presetScreen").classList.remove("hidden");
    $("presetScreen").focus({ preventScroll: true });
  }
  function presetSummary(p) {
    const parts = [];
    if (p.beneficiary) parts.push(p.beneficiary);
    if (p.accountCode) parts.push(p.accountCode + " " + acctLabel(p.accountCode, acctName(p.accountCode)));
    if (p.amount) parts.push(groupDigits(p.amount) + " " + CURRENCY);
    if (p.method) parts.push(METHOD_LABELS[p.method] || p.method);
    return parts.join(" · ");
  }
  function applyPreset(p) {
    try { localStorage.setItem(LAST_PRESET, p.id); } catch (_) {}
    renderPresets();
    // Presets are shared across missions, so the code may need translating and
    // may not exist here at all.
    let missingAccount = false;
    if (p.accountCode) {
      const pCode = translateCode(p.accountCode);
      if (pCode) setAccount(pCode);
      else { setAccount(""); missingAccount = true; }
    }
    if (p.beneficiary) { $("beneficiary").value = p.beneficiary; maybeApplyDefaultSignature(); }
    $("description").value = p.description || "";
    if (p.amount) setAmount(p.amount); else setAmount(0);
    if (p.method) selectMethod(p.method);
    if (missingAccount) toast(`${titleCase(mission) || "This mission"} doesn't have that account. Pick another.`, "err");
    goToFirstEmpty();
  }

  function buildPresetAccountSelect() {
    const sel = $("pAccount");
    sel.innerHTML = '<option value="">None</option>' +
      acctOrder().map((c) => `<option value="${escapeHtml(c)}">${escapeHtml(c + "  " + acctLabel(c, acctCodes()[c]))}</option>`).join("");
  }
  function renderPresetManageList() {
    const wrap = $("presetManageList");
    const presets = loadPresets();
    if (!presets.length) { wrap.innerHTML = `<div class="hint">No presets yet.</div>`; return; }
    wrap.innerHTML = presets.map((p) =>
      `<div class="preset-item">` +
      `<button type="button" class="pm-use" data-use="${escapeHtml(p.id)}">${escapeHtml(p.label)}` +
      `<span class="pm-sub">${escapeHtml(presetSummary(p))}</span></button>` +
      `<button type="button" class="pm-del" data-del="${escapeHtml(p.id)}">Delete</button></div>`
    ).join("");
    wrap.querySelectorAll("[data-use]").forEach((b) =>
      b.addEventListener("click", () => {
        const p = loadPresets().find((x) => x.id === b.dataset.use);
        $("presetScreen").classList.add("hidden"); $("tab-new").click();
        if (p) applyPreset(p);
      }));
    wrap.querySelectorAll("[data-del]").forEach((b) =>
      b.addEventListener("click", () => {
        if (!b.classList.contains("sure")) {          // the first tap asks, the second deletes
          b.classList.add("sure"); b.textContent = "Sure?";
          setTimeout(() => { b.classList.remove("sure"); b.textContent = "Delete"; }, 3000);
          return;
        }
        savePresets(loadPresets().filter((x) => x.id !== b.dataset.del));
        renderPresetManageList(); renderPresets();
      }));
  }
  function openPresetModal() {
    buildPresetAccountSelect();
    $("pName").value = "";
    $("pBeneficiary").value = $("beneficiary").value.trim();
    $("pAccount").value = selectedAccount || "";
    $("pDesc").value = $("description").value.trim();
    const a = amountValue();
    $("pAmount").value = a ? String(Math.abs(a)) : "";
    $("pMethod").value = method || "";
    $("presetModal").classList.remove("hidden");
  }
  function wirePresets() {
    try {
      const raw = localStorage.getItem("workingfund_presets");
      if (raw) {
        const arr = JSON.parse(raw);
        const cleaned = arr.filter((p) => RETIRED_PRESET_IDS.indexOf(p.id) === -1);
        if (cleaned.length !== arr.length) savePresets(cleaned);
      }
    } catch (_) {}
    renderPresets();
    $("openPresets").addEventListener("click", openPresetScreen);
    $("closePresets").addEventListener("click", () => $("presetScreen").classList.add("hidden"));
    $("addPreset").addEventListener("click", openPresetModal);
    $("cancelPreset").addEventListener("click", () => $("presetModal").classList.add("hidden"));
    $("savePreset").addEventListener("click", () => {
      const label = $("pName").value.trim();
      if (!label) { toast("Enter a preset name", "err"); return; }
      const amt = parseInt(($("pAmount").value || "").replace(/\D/g, ""), 10);
      const preset = {
        id: "p_" + Math.abs(hashStr(label + ":" + Date.now())).toString(36),
        label,
        beneficiary: $("pBeneficiary").value.trim(),
        accountCode: $("pAccount").value || "",
        description: $("pDesc").value.trim(),
        amount: isNaN(amt) ? 0 : amt,
        method: $("pMethod").value || ""
      };
      const arr = loadPresets(); arr.unshift(preset); savePresets(arr);
      renderPresets(); renderPresetManageList();
      $("presetModal").classList.add("hidden");
      toast("Preset saved", "ok");
    });
  }
  function hashStr(s) { let h = 0; for (let i = 0; i < s.length; i++) { h = (h << 5) - h + s.charCodeAt(i); h |= 0; } return h; }

  const SIGS_KEY = "workingfund_signatures";
  const normName = (s) => String(s == null ? "" : s).trim().toLowerCase();
  function loadSignatures() { try { return JSON.parse(localStorage.getItem(SIGS_KEY) || "[]"); } catch (_) { return []; } }
  function saveSignatures(arr) { localStorage.setItem(SIGS_KEY, JSON.stringify(arr)); }
  function findDefaultSignature(name) {
    const key = normName(name);
    if (!key) return null;
    return loadSignatures().find((x) => normName(x.name) === key) || null;
  }
  function maybeApplyDefaultSignature() {
    if (signature && !signatureIsDefault) return;
    const match = findDefaultSignature($("beneficiary").value);
    if (match && match.sig) {
      signature = match.sig; signatureIsDefault = true;
    } else if (signatureIsDefault) {
      signature = null; signatureIsDefault = false;
    }
    renderSignaturePreview();
  }

  let editingSigId = null;
  let pendingSig = null;

  function renderSigFormPreview() {
    const wrap = $("sigLibPreview");
    if (!pendingSig) {
      wrap.classList.add("empty");
      wrap.innerHTML = `<span class="sig-empty-text">No signature</span>`;
      $("sigLibRemove").classList.add("hidden");
      $("sigLibCollect").textContent = "Sign";
      return;
    }
    wrap.classList.remove("empty");
    const w = wrap.clientWidth || 320, h = 80;
    const c = document.createElement("canvas"); c.width = w; c.height = h;
    drawSignature(c, pendingSig, 6);
    wrap.innerHTML = ""; c.style.width = w + "px"; c.style.height = h + "px";
    wrap.appendChild(c);
    $("sigLibRemove").classList.remove("hidden");
    $("sigLibCollect").textContent = "Sign again";
  }
  function resetSigForm() {
    editingSigId = null; pendingSig = null;
    $("sigLibName").value = "";
    $("sigLibSave").textContent = "Save signature";
    $("sigLibCancelEdit").classList.add("hidden");
    renderSigFormPreview();
  }
  function startEditSig(id) {
    const s = loadSignatures().find((x) => x.id === id);
    if (!s) return;
    editingSigId = id; pendingSig = s.sig || null;
    $("sigLibName").value = s.name || "";
    $("sigLibSave").textContent = "Update signature";
    $("sigLibCancelEdit").classList.remove("hidden");
    renderSigFormPreview();
    $("sigLibName").focus();
  }
  function renderSigLibList() {
    const wrap = $("sigLibList");
    const sigs = loadSignatures();
    if (!sigs.length) { wrap.innerHTML = `<div class="hint">No saved signatures yet.</div>`; return; }
    wrap.innerHTML = sigs.map((s) => {
      const strokes = s.sig && s.sig.s ? s.sig.s.length : 0;
      return `<div class="sig-lib-row">` +
        `<div class="pm-text">${escapeHtml(s.name)}` +
        `<span class="pm-sub">${strokes} stroke${strokes === 1 ? "" : "s"}</span></div>` +
        `<canvas class="sig-mini" width="96" height="38" data-mini="${s.id}"></canvas>` +
        `<button type="button" class="btn small" data-edit="${s.id}">Edit</button>` +
        `<button type="button" class="btn small danger" data-del="${s.id}">Delete</button>` +
        `</div>`;
    }).join("");
    sigs.forEach((s) => { const c = wrap.querySelector(`[data-mini="${s.id}"]`); if (c && s.sig) drawSignature(c, s.sig, 4); });
    wrap.querySelectorAll("[data-edit]").forEach((b) =>
      b.addEventListener("click", () => startEditSig(b.dataset.edit)));
    wrap.querySelectorAll("[data-del]").forEach((b) =>
      b.addEventListener("click", () => {
        saveSignatures(loadSignatures().filter((x) => x.id !== b.dataset.del));
        if (editingSigId === b.dataset.del) resetSigForm();
        renderSigLibList();
        maybeApplyDefaultSignature();
        toast("Signature deleted", "ok");
      }));
  }
  function openSigLib() {
    resetSigForm();
    renderSigLibList();
    $("sigLibModal").classList.remove("hidden");
    setTimeout(() => $("sigLibName").focus(), 30);
  }
  function wireSigLib() {
    $("openSigLib").addEventListener("click", openSigLib);
    $("sigLibClose").addEventListener("click", () => $("sigLibModal").classList.add("hidden"));
    $("sigLibCancelEdit").addEventListener("click", resetSigForm);
    $("sigLibCollect").addEventListener("click", () =>
      openSignaturePad(pendingSig, (sig) => { pendingSig = sig; renderSigFormPreview(); }));
    $("sigLibRemove").addEventListener("click", () => { pendingSig = null; renderSigFormPreview(); });
    $("sigLibSave").addEventListener("click", () => {
      const name = $("sigLibName").value.trim();
      if (!name) { toast("Enter a name", "err"); return; }
      if (!pendingSig) { toast("Sign first", "err"); return; }
      const arr = loadSignatures();
      const clash = arr.find((x) => normName(x.name) === normName(name) && x.id !== editingSigId);
      if (clash) { toast("That name already has a signature", "err"); return; }
      if (editingSigId) {
        const i = arr.findIndex((x) => x.id === editingSigId);
        if (i !== -1) arr[i] = { id: editingSigId, name, sig: pendingSig };
      } else {
        arr.push({ id: "s_" + Math.abs(hashStr(name + ":" + Date.now())).toString(36), name, sig: pendingSig });
      }
      saveSignatures(arr);
      toast(editingSigId ? "Signature updated" : "Signature saved", "ok");
      resetSigForm();
      renderSigLibList();
      maybeApplyDefaultSignature();
    });
  }

  function compressImage(file, maxDim, quality) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onerror = reject;
      reader.onload = () => {
        const img = new Image();
        img.onerror = reject;
        img.onload = () => {
          let { width, height } = img;
          if (width >= height && width > maxDim) { height = Math.round((height * maxDim) / width); width = maxDim; }
          else if (height > maxDim) { width = Math.round((width * maxDim) / height); height = maxDim; }
          const c = document.createElement("canvas");
          c.width = width; c.height = height;
          const ctx = c.getContext("2d");
          ctx.fillStyle = "#fff"; ctx.fillRect(0, 0, width, height);
          ctx.drawImage(img, 0, 0, width, height);
          resolve(c.toDataURL("image/jpeg", quality));
        };
        img.src = reader.result;
      };
      reader.readAsDataURL(file);
    });
  }
  const kbOf = (dataUrl) => Math.round((dataUrl.length * 0.75) / 1024);
  function wirePhoto(inputs, previewId, setter) {
    const preview = $(previewId);
    function show(dataUrl, file) {
      setter(dataUrl);
      const img = `<img src="${dataUrl}" alt="">`;
      preview.innerHTML = (window.ReceiptScanner ? `<button type="button" class="adjust" aria-label="Adjust the photo">${img}</button>` : img) +
        `<button type="button" class="remove" aria-label="Remove the photo">&times;</button>`;
      preview.classList.remove("hidden");
      preview.querySelector(".remove").addEventListener("click", () => {
        setter(""); preview.innerHTML = ""; preview.classList.add("hidden");
      });
      if (window.ReceiptScanner) preview.querySelector(".adjust").addEventListener("click", () => pick(file));
    }
    // The scanner resolves null on Cancel and "original" to keep the photo as it is.
    async function pick(file) {
      let out = "original", scanFailed = false;
      if (window.ReceiptScanner) {
        try { out = await window.ReceiptScanner.scan(file); }
        catch (_) { scanFailed = true; }
      }
      if (out === null) return;
      if (!scanFailed && out !== "original") { show(out, file); return; }
      try {
        show(await compressImage(file, 1100, 0.55), file);
        if (scanFailed) toast("Couldn't scan it, so the photo was kept as it is", "err");
      } catch (_) { toast("Couldn't open that photo", "err"); }
    }
    inputs.forEach((inp) => inp.addEventListener("change", async (e) => {
      const file = e.target.files && e.target.files[0];
      if (!file) return;
      await pick(file);
      e.target.value = "";
    }));
  }

  function clearZoneFund() { zoneFund = null; zoneFundPdf = ""; zoneAttachState = ""; }

  function renderZoneFundPreview() {
    $("addZoneFund").classList.toggle("filled", !!zoneFund);
    $("zoneLabel").textContent = !zoneFund ? "Zone fund" : zoneAttachState === "ready" ? "Sheet attached"
      : zoneAttachState === "loading" ? "Attaching sheet" : "Sheet in review";
    $("zoneValue").textContent = zoneFund ? `${zoneFund.zone}, ${zoneFund.type === "sante" ? "Health" : "Transport"}` : "Add";
  }

  function startZoneAttach() {
    const zf = zoneFund;
    if (!zf) return;
    const base = apiBase();
    if (!base) { zoneAttachState = "deferred"; renderZoneFundPreview(); return; }
    const stillCurrent = () => zoneFund && zoneFund.sheetId === zf.sheetId && zoneFund.type === zf.type;
    zoneAttachState = "loading";
    renderZoneFundPreview();
    fetch(base + "/zone-pdf?sheetId=" + encodeURIComponent(zf.sheetId) + "&type=" + encodeURIComponent(zf.type))
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then((d) => {
        if (!stillCurrent()) return;
        if (d && d.pdf) { zoneFundPdf = d.pdf; zoneAttachState = "ready"; }
        else { zoneAttachState = "deferred"; }
        renderZoneFundPreview();
      })
      .catch(() => { if (stillCurrent()) { zoneAttachState = "deferred"; renderZoneFundPreview(); } });
  }
  function wireZoneFund() {
    const sel = $("zoneSelect");
    if (!sel) return;
    sel.innerHTML = ZONES.map((z, i) => `<option value="${i}">${escapeHtml(z.name)}</option>`).join("");
    let ztype = "transport";
    function setZType(t) {
      ztype = t;
      document.querySelectorAll("#zoneTypeRow .seg").forEach((b) =>
        b.setAttribute("aria-pressed", String(b.dataset.ztype === t)));
    }
    document.querySelectorAll("#zoneTypeRow .seg").forEach((b) =>
      b.addEventListener("click", () => setZType(b.dataset.ztype)));
    $("addZoneFund").addEventListener("click", () => {
      if (!ZONES.length) { toast("There are no zones to choose from", "err"); return; }
      setZType(zoneFund ? zoneFund.type : "transport");
      if (zoneFund) { const i = ZONES.findIndex((z) => z.id === zoneFund.sheetId); if (i >= 0) sel.value = String(i); }
      $("zoneRemove").classList.toggle("hidden", !zoneFund);
      $("zoneModal").classList.remove("hidden");
    });
    $("zoneRemove").addEventListener("click", () => {
      clearZoneFund(); renderZoneFundPreview(); $("zoneModal").classList.add("hidden");
    });
    $("zoneCancel").addEventListener("click", () => $("zoneModal").classList.add("hidden"));
    $("zoneConfirm").addEventListener("click", () => {
      const z = ZONES[parseInt(sel.value, 10)];
      if (!z) { toast("Pick a zone", "err"); return; }
      if (!ztype) { toast("Pick Transport or Health", "err"); return; }
      zoneFund = { zone: z.name, sheetId: z.id, type: ztype };
      zoneFundPdf = ""; zoneAttachState = "";
      const acct = (chart().zoneAccounts || {})[ztype];
      if (acct && acctCodes()[acct]) setAccount(acct);
      $("zoneModal").classList.add("hidden");
      renderZoneFundPreview();
      startZoneAttach();
    });
  }

  function drawSignature(canvas, sig, pad) {
    const ctx = canvas.getContext("2d");
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    if (!sig || !sig.s || !sig.s.length) return;
    pad = pad || 0;
    const scale = Math.min((canvas.width - 2 * pad) / sig.w, (canvas.height - 2 * pad) / sig.h);
    const ox = (canvas.width - sig.w * scale) / 2, oy = (canvas.height - sig.h * scale) / 2;
    ctx.lineWidth = Math.max(1.4, 2 * scale); ctx.lineCap = "round"; ctx.lineJoin = "round"; ctx.strokeStyle = "#1a2228";
    sig.s.forEach((flat) => {
      ctx.beginPath();
      for (let i = 0; i < flat.length; i += 2) {
        const x = ox + flat[i] * scale, y = oy + flat[i + 1] * scale;
        if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
      }
      ctx.stroke();
    });
  }
  function renderSignaturePreview() {
    $("sigLabel").textContent = signature && signatureIsDefault ? "Saved signature" : "Signature";
    showSignature($("collectSigBtn"), $("sigPreview"), signature, "Sign");
    showSignature($("secondSigBtn"), $("secondSigPreview"), secondSignature, "Add");
    $("secondSigBtn").classList.toggle("hidden", !signature && !secondSignature);
  }
  function showSignature(button, wrap, sig, empty) {
    button.classList.toggle("filled", !!sig);
    wrap.textContent = sig ? "" : empty;
    if (!sig) return;
    const c = document.createElement("canvas"); c.width = 240; c.height = 56;
    drawSignature(c, placeSignature(sig, 0, 240, 56), 0);
    wrap.appendChild(c);
  }
  // The strokes alone, without the empty space around them, centred in a box of w by h that starts at x.
  function placeSignature(sig, x, w, h) {
    const xs = [], ys = [];
    sig.s.forEach((f) => f.forEach((v, i) => (i % 2 ? ys : xs).push(v)));
    const min = (a) => a.reduce((m, v) => Math.min(m, v), Infinity), max = (a) => a.reduce((m, v) => Math.max(m, v), -Infinity);
    const x0 = min(xs), y0 = min(ys), sw = Math.max(max(xs) - x0, 1), sh = Math.max(max(ys) - y0, 1);
    const k = Math.min((w * 0.88) / sw, (h * 0.88) / sh), ox = x + (w - sw * k) / 2, oy = (h - sh * k) / 2;
    return { w, h, s: sig.s.map((f) => f.map((v, i) => Math.round(i % 2 ? oy + (v - y0) * k : ox + (v - x0) * k))) };
  }
  // Two signatures travel as one drawing, each in its own half of the box on the printed record (about 5 to 1).
  function joinSignatures(a, b) {
    if (!a || !b) return a || b;
    return { w: 500, h: 100, s: placeSignature(a, 0, 250, 100).s.concat(placeSignature(b, 250, 250, 100).s) };
  }
  function wireSignature() {
    const modal = $("sigModal");
    const canvas = $("sigCanvas");
    const ctx = canvas.getContext("2d");
    let strokes = [], current = null, drawing = false, lastX = 0, lastY = 0;
    let onSaveCb = null;

    function sizeCanvas() {
      const wrap = $("sigCanvasWrap");
      const dpr = window.devicePixelRatio || 1;
      const w = wrap.clientWidth, h = wrap.clientHeight;
      canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.lineWidth = 2.2; ctx.lineCap = "round"; ctx.lineJoin = "round"; ctx.strokeStyle = "#1a2228";
      canvas._w = w; canvas._h = h; redraw();
    }
    function redraw() {
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      strokes.forEach((flat) => {
        ctx.beginPath();
        for (let i = 0; i < flat.length; i += 2) { if (i === 0) ctx.moveTo(flat[i], flat[i + 1]); else ctx.lineTo(flat[i], flat[i + 1]); }
        ctx.stroke();
      });
    }
    function pos(e) { const r = canvas.getBoundingClientRect(); return { x: Math.round(e.clientX - r.left), y: Math.round(e.clientY - r.top) }; }
    function down(e) { e.preventDefault(); drawing = true; current = []; const p = pos(e); lastX = p.x; lastY = p.y; current.push(p.x, p.y); ctx.beginPath(); ctx.moveTo(p.x, p.y); }
    function move(e) {
      if (!drawing) return; e.preventDefault(); const p = pos(e);
      if (Math.abs(p.x - lastX) + Math.abs(p.y - lastY) < 2) return;
      lastX = p.x; lastY = p.y; current.push(p.x, p.y); ctx.lineTo(p.x, p.y); ctx.stroke();
    }
    function up() { if (!drawing) return; drawing = false; if (current && current.length >= 2) strokes.push(current); current = null; }

    canvas.addEventListener("pointerdown", down);
    canvas.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);

    openSignaturePad = function (initial, onSave) {
      onSaveCb = typeof onSave === "function" ? onSave : null;
      strokes = initial && initial.s ? initial.s.map((a) => a.slice()) : [];
      modal.classList.remove("hidden");
      requestAnimationFrame(sizeCanvas);
    };

    $("collectSigBtn").addEventListener("click", () =>
      openSignaturePad(signature, (sig) => { signature = sig; signatureIsDefault = false; renderSignaturePreview(); }));
    $("secondSigBtn").addEventListener("click", () =>
      openSignaturePad(secondSignature, (sig) => { secondSignature = sig; renderSignaturePreview(); }));
    $("sigClear").addEventListener("click", () => { strokes = []; redraw(); });
    $("sigCancel").addEventListener("click", () => modal.classList.add("hidden"));
    $("sigSave").addEventListener("click", () => {
      const nonEmpty = strokes.filter((s) => s.length >= 2);
      const sig = nonEmpty.length ? { w: canvas._w, h: canvas._h, s: nonEmpty } : null;
      modal.classList.add("hidden");
      if (onSaveCb) onSaveCb(sig);
    });
  }

  async function loadWaveBalance() {
    if (!mission) { renderWaveBalance(null); return; }
    const localRaw = localStorage.getItem(balanceKey());
    if (localRaw != null && localRaw !== "") { renderWaveBalance(parseInt(localRaw, 10)); return; }
    let val = null;
    const base = apiBase();
    if (base) {
      try { const r = await fetch(base + "/balance?mission=" + encodeURIComponent(mission)); if (r.ok) { val = (await r.json()).wave; } }
      catch (_) {}
    }
    renderWaveBalance(val);
  }
  function renderWaveBalance(val) {
    const el = $("waveBalance");
    if (val == null || isNaN(val)) { el.textContent = "N/A"; el.classList.add("empty"); }
    else { el.textContent = groupDigits(val); el.classList.remove("empty"); }
  }
  function currentWave() { const t = $("waveBalance").textContent.replace(/[^\d-]/g, ""); return t ? parseInt(t, 10) : 0; }
  async function saveWaveBalance(val) {
    localStorage.setItem(balanceKey(), String(val));
    renderWaveBalance(val);
    const base = apiBase();
    if (base) { try { await fetch(base + "/balance", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ wave: val, mission }) }); } catch (_) {} }
  }
  function wireWave() {
    $("editWaveBtn").addEventListener("click", () => {
      $("waveInput").value = String(currentWave() || "");
      $("waveEditRow").classList.remove("hidden"); $("waveInput").focus();
    });
    $("cancelWaveBtn").addEventListener("click", () => $("waveEditRow").classList.add("hidden"));
    $("saveWaveBtn").addEventListener("click", () => {
      const v = parseInt($("waveInput").value.replace(/\D/g, ""), 10);
      if (!isNaN(v)) saveWaveBalance(v);
      $("waveEditRow").classList.add("hidden");
    });
  }

  function loadRecent(m) { try { return JSON.parse(localStorage.getItem(recentKey(m)) || "[]"); } catch (_) { return []; } }
  function pushRecent(tx) {
    const arr = loadRecent();
    arr.unshift({
      at: tx.clientCreatedAt, beneficiary: tx.beneficiary,
      accountCode: tx.accountCode, amount: tx.amount, currency: tx.currency, method: tx.method
    });
    localStorage.setItem(recentKey(), JSON.stringify(arr.slice(0, 10)));
  }
  function fmtRecentDate(iso) {
    const d = new Date(iso); if (isNaN(d)) return "";
    return d.toLocaleDateString(undefined, { month: "short", day: "numeric" }) + " " +
      d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
  }
  function renderRecent() {
    const list = $("recentList");
    const items = loadRecent();
    if (!items.length) { list.innerHTML = `<div class="blank">No recent transactions</div>`; return; }
    list.innerHTML = items.map((r) => {
      const neg = r.amount < 0;
      const amt = (neg ? "-" : "") + groupDigits(Math.abs(r.amount));
      return `<div class="recent-row">` +
        codeHtml(r.accountCode) +
        `<span class="r-main"><span class="r-who">${escapeHtml(r.beneficiary || "")}</span>` +
        `<span class="r-meta">${fmtRecentDate(r.at)} · ${escapeHtml(METHOD_LABELS[r.method] || r.method || "")}</span></span>` +
        `<span class="r-amt ${neg ? "neg" : ""}">${amt}</span></div>`;
    }).join("");
  }
  function wireRecent() {
    $("clearRecent").addEventListener("click", () => {
      localStorage.removeItem(recentKey()); renderRecent(); toast("Cleared", "ok");
    });
  }

  function loadHistory() {
    try { return JSON.parse(localStorage.getItem(HISTORY_KEY) || "[]"); } catch (_) { return []; }
  }
  function pushHistory(tx) {
    const entry = {
      beneficiary: tx.beneficiary || "", accountCode: tx.accountCode || "",
      description: tx.description || "", amount: Math.abs(tx.amount || 0),
      sign: (tx.amount || 0) < 0 ? -1 : 1, method: tx.method || ""
    };
    if (!entry.beneficiary && !entry.description) return;
    const arr = loadHistory();
    const key = (e) => [e.beneficiary, e.accountCode, e.description, e.amount, e.sign, e.method].join("|").toLowerCase();
    const k = key(entry);
    const deduped = arr.filter((e) => key(e) !== k);
    deduped.unshift(entry);
    localStorage.setItem(HISTORY_KEY, JSON.stringify(deduped.slice(0, HISTORY_CAP)));
  }
  function matchHistory(q) {
    q = (q || "").trim().toLowerCase();
    const seen = new Set();
    return loadHistory().filter((e) => {
      const hay = (e.beneficiary + " " + e.description + " " + acctName(e.accountCode)).toLowerCase();
      if (hay.indexOf(q) === -1) return false;
      const k = [e.beneficiary, e.accountCode, e.description, e.amount, e.sign, e.method].join("|").toLowerCase();
      if (seen.has(k)) return false;
      seen.add(k); return true;
    }).slice(0, 5);
  }
  function suggestionRowHtml(e) {
    const acct = e.accountCode ? `${e.accountCode} ${acctLabel(e.accountCode, acctName(e.accountCode))}` : "";
    const amt = e.amount ? (e.sign < 0 ? "-" : "") + groupDigits(e.amount) + " " + CURRENCY : "";
    const meta = [acct, amt, METHOD_LABELS[e.method] || ""].filter(Boolean).join(" · ");
    return `<div class="ac-opt" role="option">` +
      `<span class="ac-who">${escapeHtml(e.beneficiary || e.description || "(no name)")}</span>` +
      (meta ? `<span class="ac-meta">${escapeHtml(meta)}</span>` : "") + `</div>`;
  }
  function applyHistoryEntry(e) {
    if (e.beneficiary) $("beneficiary").value = e.beneficiary;
    const eCode = translateCode(e.accountCode);
    if (eCode) setAccount(eCode);
    $("description").value = e.description || "";
    if (e.amount) { setAmount(e.amount); if (e.sign < 0) { amountSign = -1; renderAmount(); } }
    if (e.method) selectMethod(e.method);
    maybeApplyDefaultSignature();
    goToFirstEmpty();
  }
  function wireAutocomplete(inputId, panelId) {
    const input = $(inputId), panel = $(panelId);
    let active = -1, items = [];
    function close() { panel.classList.add("hidden"); panel.innerHTML = ""; active = -1; items = []; }
    function open(matches) {
      items = matches;
      if (!matches.length) { close(); return; }
      panel.innerHTML = matches.map(suggestionRowHtml).join("");
      panel.classList.remove("hidden");
      active = -1;
      panel.querySelectorAll(".ac-opt").forEach((el, i) => {
        el.addEventListener("mousedown", (ev) => { ev.preventDefault(); const picked = items[i]; close(); applyHistoryEntry(picked); });
      });
    }
    function highlight() {
      panel.querySelectorAll(".ac-opt").forEach((el, i) => el.classList.toggle("active", i === active));
    }
    // An empty beneficiary offers the latest transactions: one tap fills the whole form.
    const suggest = () => open(input.value.trim() || inputId === "beneficiary" ? matchHistory(input.value) : []);
    input.addEventListener("input", suggest);
    input.addEventListener("focus", () => { if (!input.value.trim()) suggest(); });
    input.addEventListener("keydown", (e) => {
      if (panel.classList.contains("hidden")) return;
      if (e.key === "ArrowDown") { e.preventDefault(); active = Math.min(active + 1, items.length - 1); highlight(); }
      else if (e.key === "ArrowUp") { e.preventDefault(); active = Math.max(active - 1, 0); highlight(); }
      else if (e.key === "Enter" && active >= 0) { e.preventDefault(); const picked = items[active]; close(); applyHistoryEntry(picked); }
      else if (e.key === "Escape") { close(); }
    });
    input.addEventListener("blur", () => setTimeout(close, 120));
  }

  function setGeoStatus(text, kind) {
    const el = $("geoStatus");
    if (!el) return;
    el.textContent = text || "";
    el.className = "geo-status" + (kind ? " " + kind : "");
  }
  const GOOD_ACCURACY_M = 65;
  function metersBetween(aLat, aLon, bLat, bLon) {
    const R = 6371000, toRad = Math.PI / 180;
    const dLat = (bLat - aLat) * toRad, dLon = (bLon - aLon) * toRad;
    const s = Math.sin(dLat / 2) ** 2 +
              Math.cos(aLat * toRad) * Math.cos(bLat * toRad) * Math.sin(dLon / 2) ** 2;
    return 2 * R * Math.asin(Math.sqrt(s));
  }
  function onGeoOk(pos) {
    const c = pos && pos.coords;
    if (!c) return;
    const acc = c.accuracy != null ? Math.round(c.accuracy) : null;
    if (lastPosition && lastPosition.accuracy != null && acc != null && acc > lastPosition.accuracy) {
      const moved = metersBetween(lastPosition.lat, lastPosition.lon, c.latitude, c.longitude);
      if (moved < lastPosition.accuracy + acc) return;
    }
    lastPosition = {
      lat: c.latitude, lon: c.longitude, accuracy: acc,
      at: new Date().toISOString()
    };
    const txt = acc != null ? ` (±${acc} m)` : "";
    if (acc != null && acc > GOOD_ACCURACY_M) setGeoStatus("Locating…" + txt);
    else setGeoStatus("Location ready" + txt, "ok");
  }
  function onGeoErr() {
    setGeoStatus("Location Unavailable", "warn");
  }
  function startGeolocation() {
    if (!("geolocation" in navigator)) { setGeoStatus("Location Unavailable", "warn"); return; }
    setGeoStatus("Getting location…");
    try {
      geoWatchId = navigator.geolocation.watchPosition(onGeoOk, onGeoErr, {
        enableHighAccuracy: true, maximumAge: 0, timeout: 27000
      });
    } catch (_) { setGeoStatus("Location Unavailable", "warn"); }
  }

  function loadOutbox(m) { try { return JSON.parse(localStorage.getItem(outboxKey(m)) || "[]"); } catch (_) { return []; } }
  function saveOutbox(arr, m) { localStorage.setItem(outboxKey(m), JSON.stringify(arr)); renderOutbox(); }
  function renderOutbox() {
    const n = loadOutbox().length, box = $("outbox");
    $("waitingCount").textContent = n;
    $("waitingCount").classList.toggle("hidden", n === 0);
    if (n === 0) { box.classList.add("hidden"); return; }
    $("outboxText").textContent = `${n} ${titleCase(mission)} transaction${n > 1 ? "s" : ""} waiting to sync`;
    box.classList.remove("hidden");
  }
  // A transaction keeps the same id however often it is sent; the server saves an id once.
  function newClientId() {
    return Array.from(crypto.getRandomValues(new Uint8Array(12)), (b) => b.toString(16).padStart(2, "0")).join("");
  }
  // On a bad connection a request can hang for minutes; give up and retry later.
  async function fetchWithin(ms, url, options) {
    const stop = new AbortController(), timer = setTimeout(() => stop.abort(), ms);
    try {
      const r = await fetch(url, Object.assign({ signal: stop.signal }, options));
      return { ok: r.ok, status: r.status, body: await r.json().catch(() => null) };
    } finally { clearTimeout(timer); }
  }
  async function postTransaction(tx) {
    const base = apiBase();
    if (!base) throw new Error("offline");
    const r = await fetchWithin(90000, base + "/transactions", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(tx) });
    // Only the server's own answer counts: a Wi-Fi sign-in page also says "OK".
    if (!r.ok || !r.body || !r.body._id) throw new Error("HTTP " + r.status);
  }
  // Always read the list again before changing it: another save may have added to it.
  function addToOutbox(tx) {
    try { saveOutbox(loadOutbox(tx.mission).concat([tx]), tx.mission); return true; }
    catch (_) { return false; }             // the phone's storage is full
  }
  function removeFromOutbox(tx) {
    saveOutbox(loadOutbox(tx.mission).filter((t) => t.clientId !== tx.clientId), tx.mission);
  }
  // Transactions queued by the older version have no id yet.
  function outboxWithIds(m) {
    const items = loadOutbox(m);
    if (items.some((t) => !t.clientId)) {
      items.forEach((t) => { if (!t.clientId) t.clientId = newClientId(); });
      saveOutbox(items, m);
    }
    return items;
  }
  let syncing = false;
  async function syncOutbox(silent) {
    if (syncing) { if (!silent) toast("Already syncing"); return; }
    syncing = true;
    try {
      const items = [].concat(...MISSIONS.map((m) => outboxWithIds(m))).filter((t) => t.clientId !== sendingId);
      if (!items.length) { if (!silent) toast("Nothing to sync"); return; }
      if (!apiBase()) { if (!silent) toast("This page has no server address", "err"); return; }
      let left = 0;
      for (const tx of items) { try { await postTransaction(tx); removeFromOutbox(tx); } catch (_) { left++; } }
      if (!left) toast(`Synced ${items.length}`, "ok");
      else if (!silent || left < items.length) toast(`Synced ${items.length - left}, ${left} left`, "err");
    } catch (_) {
      if (!silent) toast("Couldn't sync", "err");
    } finally { syncing = false; }
  }
  function wireSync() {
    $("syncBtn").addEventListener("click", () => syncOutbox(false));
    const quietly = () => { if (apiBase() && navigator.onLine !== false) syncOutbox(true); };
    window.addEventListener("online", quietly);
    document.addEventListener("visibilitychange", () => { if (!document.hidden) quietly(); });
    setInterval(quietly, 60 * 1000);
    quietly();
  }
  function clearError(id) {
    const label = $(id).querySelector(".field-label");
    $(id).classList.remove("invalid");
    if (label && label.dataset.text) { label.textContent = label.dataset.text; delete label.dataset.text; }
  }
  // Marks every field that still needs something. Returns the first one, or null.
  function validate() {
    const checks = [
      ["missionField", !mission, "Choose a mission"],
      ["beneficiaryField", !$("beneficiary").value.trim(), "Enter a beneficiary"],
      ["amountField", amountValue() === 0, "Enter an amount"],
      ["accountField", !selectedAccount, "Choose an account"],
      ["methodField", !method, "Choose Cash, Wave or Orange Money"]
    ];
    let first = null;
    checks.forEach(([id, bad, text]) => {
      clearError(id);
      if (!bad) return;
      const label = $(id).querySelector(".field-label");
      if (label) { label.dataset.text = label.textContent; label.textContent = text; }
      $(id).classList.add("invalid");
      if (!first) { first = $(id); toast(text, "err"); }
    });
    return first;
  }
  function resetForm() {
    $("txForm").reset();
    setAccount("");
    amountSign = 1; amountDigits = ""; method = "";
    receiptImage = ""; secondImage = ""; clearZoneFund(); signature = null; signatureIsDefault = false; secondSignature = null;
    ["beneficiaryField", "amountField", "accountField", "methodField"].forEach(clearError);
    renderAmount();
    document.querySelectorAll("#methodRow .seg").forEach((x) => x.setAttribute("aria-pressed", "false"));
    ["receiptPreview", "secondPreview"].forEach((id) => { $(id).innerHTML = ""; $(id).classList.add("hidden"); });
    $("secondReceiptField").classList.add("hidden");
    $("photosRow").classList.remove("two");
    renderZoneFundPreview();
    renderSignaturePreview();
  }
  let sendingId = "";                 // being sent by the form right now
  let unsaved = null;                 // a try that was neither sent nor queued: {id, content}
  const attempt = (fn) => { try { fn(); } catch (_) {} };      // the phone's storage may be full
  function wireSubmit() {
    $("txForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const err = validate();
      if (err) {
        const input = err.querySelector("input, .seg, .combo-trigger, select");
        if (input) input.focus({ preventScroll: true });
        return;
      }
      if (!signature) {
        const d = findDefaultSignature($("beneficiary").value);
        if (d && d.sig) { signature = d.sig; signatureIsDefault = true; }
      }
      const tx = {
        mission, beneficiary: $("beneficiary").value.trim(),
        accountCode: selectedAccount, accountName: acctName(selectedAccount),
        description: $("description").value.trim(), amount: amountValue(),
        currency: CURRENCY, method, receiptImage,
        secondReceiptImage: SECOND_RECEIPT[method] ? secondImage : "",
        signature: joinSignatures(signature, secondSignature), location: lastPosition, zoneFund: zoneFund || null, zoneFundPdf: zoneFundPdf || "",
        clientCreatedAt: new Date().toISOString(), logged: false
      };
      // Trying the very same form again keeps its id, in case the first try did arrive.
      const content = JSON.stringify(Object.assign({}, tx, { location: null, clientCreatedAt: "" }));
      tx.clientId = unsaved && unsaved.content === content ? unsaved.id : newClientId();
      // Lock the mission until the save is done, so the recent list, outbox and
      // Wave balance below are booked to the same mission the server receives.
      const btn = $("submitBtn"); btn.disabled = true; btn.textContent = "Saving..."; saving = true;
      try {
        sendingId = tx.clientId;
        // Queued first, so closing the page or losing the connection cannot lose it.
        const queued = addToOutbox(tx);
        try {
          await postTransaction(tx);
          attempt(() => removeFromOutbox(tx));
          toast(`Saved to ${titleCase(mission)}`, "ok");
        } catch (_) {
          if (!queued) {
            unsaved = { id: tx.clientId, content };
            toast("Not saved. Keep this page open and try again", "err");
            return;
          }
          toast("Saved on this phone. It will sync later", "ok");
        }
        unsaved = null;
        attempt(() => { pushRecent(tx); renderRecent(); });
        attempt(() => pushHistory(tx));
        if (method === "wave") attempt(() => { saveWaveBalance(currentWave() - tx.amount).catch(() => {}); });
        resetForm();
        window.scrollTo(0, 0);
      } finally {
        saving = false; sendingId = "";
        btn.disabled = false; renderSubmitLabel();
      }
    });
  }

  function escapeHtml(s) {
    return String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }
  let toastTimer = null;
  function toast(msg, kind) {
    const t = $("toast"); t.textContent = msg; t.className = "toast" + (kind ? " " + kind : "");
    if (toastTimer) clearTimeout(toastTimer); toastTimer = setTimeout(() => t.classList.add("hidden"), 2600);
  }

  function wireTabs() {
    const names = ["new", "activity", "settings"], tabs = names.map((n) => $("tab-" + n));
    function show(i) {
      tabs.forEach((t, k) => {
        t.setAttribute("aria-selected", String(k === i));
        t.tabIndex = k === i ? 0 : -1;
        $("view-" + names[k]).classList.toggle("hidden", k !== i);
      });
      window.scrollTo(0, 0);
    }
    tabs.forEach((t, i) => {
      t.addEventListener("click", () => show(i));
      t.addEventListener("keydown", (e) => {
        const step = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
        if (!step) return;
        const k = (i + step + tabs.length) % tabs.length;
        show(k); tabs[k].focus();
      });
    });
    show(0);
  }

  document.addEventListener("DOMContentLoaded", () => {
    wireTabs();
    wireEnter();
    wireAccountCombo();
    wireAmount();
    wireMethods();
    wireMission();
    wirePresets();
    wireRecent();
    wirePhoto([$("receiptCam"), $("receiptGal")], "receiptPreview", (v) => { receiptImage = v; });
    wirePhoto([$("secondCam"), $("secondGal")], "secondPreview", (v) => { secondImage = v; });
    wireZoneFund();
    wireSignature();
    wireSigLib();
    wireWave();
    wireSubmit();
    wireAutocomplete("beneficiary", "benAcPanel");
    wireAutocomplete("description", "descAcPanel");
    $("beneficiary").addEventListener("input", () => { clearError("beneficiaryField"); maybeApplyDefaultSignature(); });
    renderAmount();
    renderZoneFundPreview();
    renderSignaturePreview();
    setMission(currentMission());
    startGeolocation();
    wireSync();
  });
})();
