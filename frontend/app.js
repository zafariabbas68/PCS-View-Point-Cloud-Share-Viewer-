(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const state = window.pcsState = { list: [], ds: null, viewer: null, pick: null, boundary: [], align: [], last: {}, sections: null };
  const LS = { get: k => { try { return localStorage.getItem(k) || ''; } catch (e) { return ''; } }, set: (k, v) => { try { localStorage.setItem(k, v); } catch (e) { /* private mode */ } } };

  // ---------- helpers ----------
  const unitLabel = () => (state.ds && state.ds.unit) || 'm';
  const U = (p = 1) => { const u = unitLabel() === 'm' ? 'm' : 'ft'; return p === 1 ? u : u + (p === 2 ? '²' : '³'); };
  function fmt(v, d = 3) {
    if (v === null || v === undefined || (typeof v === 'number' && !isFinite(v))) return '–';
    if (typeof v !== 'number') return String(v);
    return v.toLocaleString(undefined, { minimumFractionDigits: 0, maximumFractionDigits: d });
  }
  function toast(msg, ms = 4000) { const t = $('toast'); t.textContent = msg; t.hidden = false; clearTimeout(toast.t); toast.t = setTimeout(() => t.hidden = true, ms); }
  const authHeaders = () => { const k = LS.get('pcs_key'); return k ? { 'X-API-Key': k } : {}; };
  async function api(path, opt = {}) {
    const headers = Object.assign({}, authHeaders(), opt.headers || {});
    let body = opt.body;
    if (opt.json !== undefined) { body = JSON.stringify(opt.json); headers['Content-Type'] = 'application/json'; }
    const r = await fetch(path, { method: opt.method || (body ? 'POST' : 'GET'), headers, body });
    if (r.status === 401) { toast('The server requires an API key - use the API key button.'); }
    if (!r.ok) {
      let msg = r.status + ' ' + r.statusText;
      try { const j = await r.json(); if (j.error) msg = j.error.message; } catch (e) { /* not json */ }
      throw new Error(msg);
    }
    return opt.raw ? r : (r.status === 204 ? null : r.json());
  }
  async function fetchBlob(url) { const r = await api(url, { raw: true }); return r.blob(); }
  async function openAuthed(url) { const b = await fetchBlob(url); window.open(URL.createObjectURL(b), '_blank'); }
  async function downloadAuthed(url, name) {
    const b = await fetchBlob(url), a = document.createElement('a');
    a.href = URL.createObjectURL(b); a.download = name; document.body.appendChild(a); a.click(); a.remove();
  }
  function busy(btn, p) {
    btn.disabled = true; const t = btn.textContent; btn.textContent = 'Working…';
    return p.finally(() => { btn.disabled = false; btn.textContent = t; });
  }
  function run(btn, out, fn) {
    out.innerHTML = '';
    return busy(btn, fn()).catch(e => { out.innerHTML = '<div class="msg err"></div>'; out.firstChild.textContent = e.message; });
  }
  function resultView(out, rows, o = {}) {
    let h = '<table class="kv">';
    rows.forEach(r => { if (r) h += `<tr class="${r[2] ? 'big' : ''}"><th>${r[0]}</th><td>${r[1]}</td></tr>`; });
    h += '</table>';
    out.innerHTML = h;
    if (o.warnings && o.warnings.length) {
      const w = document.createElement('div'); w.className = 'warnbox'; const ul = document.createElement('ul');
      o.warnings.forEach(x => { const li = document.createElement('li'); li.textContent = x; ul.appendChild(li); });
      w.appendChild(ul); out.appendChild(w);
    }
    if (o.rid) {
      const d = document.createElement('div'); d.className = 'links';
      const add = (txt, fn) => { const a = document.createElement('a'); a.textContent = txt; a.onclick = () => fn().catch(e => toast(e.message)); d.appendChild(a); };
      add('Open report', () => openAuthed(`/api/results/${o.rid}/report`));
      (o.downloads || []).forEach(([t, f, n]) => add(t, () => downloadAuthed(`/api/results/${o.rid}/download/${f}`, n)));
      out.appendChild(d);
    }
  }

  // ---------- charts ----------
  function chart(cv, series, o = {}) {
    cv.hidden = false;
    const d = window.devicePixelRatio || 1, W = cv.clientWidth * d, H = cv.clientHeight * d;
    cv.width = W; cv.height = H; const c = cv.getContext('2d');
    const css = getComputedStyle(document.body), ink = css.color, line = css.getPropertyValue('--line') || '#ccc';
    c.clearRect(0, 0, W, H); c.font = `${11 * d}px system-ui`;
    let x0 = 1e30, x1 = -1e30, y0 = 1e30, y1 = -1e30;
    series.forEach(s => s.x.forEach((x, i) => { const y = s.y[i]; if (y === null || y === undefined || !isFinite(y)) return; x0 = Math.min(x0, x); x1 = Math.max(x1, x); y0 = Math.min(y0, y); y1 = Math.max(y1, y); }));
    if (x0 > x1) { c.fillStyle = ink; c.fillText('No data', 10 * d, 20 * d); return; }
    if (y1 - y0 < 1e-9) { y0 -= 1; y1 += 1; } const pad = (y1 - y0) * 0.08; y0 -= pad; y1 += pad;
    const L = 52 * d, R = 10 * d, T = 8 * d, B = 22 * d, px = x => L + (x - x0) / (x1 - x0 || 1) * (W - L - R), py = y => H - B - (y - y0) / (y1 - y0) * (H - T - B);
    c.strokeStyle = line; c.fillStyle = ink; c.lineWidth = 1;
    for (let i = 0; i <= 4; i++) { const y = y0 + (y1 - y0) * i / 4; c.beginPath(); c.moveTo(L, py(y)); c.lineTo(W - R, py(y)); c.stroke(); c.fillText(fmt(y, 2), 4 * d, py(y) + 4 * d); }
    for (let i = 0; i <= 4; i++) { const x = x0 + (x1 - x0) * i / 4; c.fillText(fmt(x, 1), px(x) - 14 * d, H - 6 * d); }
    series.forEach(s => {
      c.strokeStyle = s.color || '#1e5eff'; c.lineWidth = (s.width || 1.6) * d; c.beginPath(); let pen = false;
      s.x.forEach((x, i) => { const y = s.y[i]; if (y === null || y === undefined || !isFinite(y)) { pen = false; return; } if (!pen) { c.moveTo(px(x), py(y)); pen = true; } else c.lineTo(px(x), py(y)); });
      c.stroke();
    });
    if (o.vline !== undefined) { c.strokeStyle = '#888'; c.setLineDash([4 * d, 4 * d]); c.beginPath(); c.moveTo(px(o.vline), T); c.lineTo(px(o.vline), H - B); c.stroke(); c.setLineDash([]); }
  }
  function heat(host, pv, unitTxt, note) {
    const cv = document.createElement('canvas'); cv.className = 'chart'; cv.style.height = 'auto'; cv.style.aspectRatio = `${pv.nx}/${pv.ny}`;
    cv.width = pv.nx; cv.height = pv.ny; const c = cv.getContext('2d'), img = c.createImageData(pv.nx, pv.ny);
    let m = 0; pv.values.forEach(v => { if (v !== null) m = Math.max(m, Math.abs(v)); }); m = m || 1;
    for (let j = 0; j < pv.ny; j++) for (let i = 0; i < pv.nx; i++) {
      const v = pv.values[j * pv.nx + i], k = ((pv.ny - 1 - j) * pv.nx + i) * 4;
      if (v === null) { img.data[k + 3] = 0; continue; }
      const t = Math.min(1, Math.abs(v) / m), base = 235;
      const col = v > 0 ? [base, base - t * 190, base - t * 190] : [base - t * 190, base - t * 130, base];   // red = cut, blue = fill
      img.data[k] = col[0]; img.data[k + 1] = col[1]; img.data[k + 2] = col[2]; img.data[k + 3] = 255;
    }
    c.putImageData(img, 0, 0); host.appendChild(cv);
    const p = document.createElement('p'); p.className = 'muted'; p.textContent = note || `Plan view, north up. Red = cut (existing above design), blue = fill. Full colour at ±${fmt(m, 2)} ${unitTxt}.`; host.appendChild(p);
  }

  // ---------- datasets ----------
  async function refreshList(selectId) {
    state.list = (await api('/api/datasets')).datasets;
    const ul = $('dsList'); ul.innerHTML = '';
    state.list.forEach(m => {
      const li = document.createElement('li'); li.className = state.ds && state.ds.id === m.id ? 'on' : '';
      const n = document.createElement('span'); n.className = 'n'; n.textContent = m.name;
      const p = document.createElement('span'); p.className = 'm'; p.textContent = fmt(m.point_count, 0) + ' pts';
      li.append(n, p); li.onclick = () => select(m.id); ul.appendChild(li);
    });
    ['cDs'].forEach(id => { const s = $(id); s.innerHTML = ''; state.list.forEach(m => s.add(new Option(m.name, m.id))); });
    if (selectId) await select(selectId);
  }
  function infoView() {
    const m = state.ds; if (!m) return;
    const e = [0, 1, 2].map(i => m.bounds_max[i] - m.bounds_min[i]);
    const box = $('dsInfo'); box.innerHTML = '';
    const rows = [['Name', m.name], ['Points', fmt(m.point_count, 0)], ['Extent X×Y×Z', `${fmt(e[0], 2)} × ${fmt(e[1], 2)} × ${fmt(e[2], 2)} ${U()}`],
      ['Z range', `${fmt(m.bounds_min[2], 3)} – ${fmt(m.bounds_max[2], 3)}`], ['Attributes', ['colour', 'intensity', 'classification'].filter((k, i) => [m.has_rgb, m.has_intensity, m.has_classification][i]).join(', ') || 'coordinates only'],
      ['SHA-256', m.sha256.slice(0, 16) + '…']];
    const t = document.createElement('table'); t.className = 'kv';
    rows.forEach(r => { const tr = t.insertRow(); const a = document.createElement('th'); a.textContent = r[0]; const b = tr.insertCell(); b.textContent = r[1]; tr.prepend(a); });
    box.appendChild(t);
    const row = document.createElement('div'); row.className = 'grid2';
    row.innerHTML = '<label>Units<select id="mUnit"><option value="m">metres</option><option value="ft">feet</option><option value="us-ft">US survey feet</option></select></label><label>CRS (e.g. EPSG:25832)<input id="mCrs" placeholder="not set"></label>';
    box.appendChild(row); $('mUnit').value = m.unit; $('mCrs').value = m.crs || '';
    const save = async () => { try { state.ds = await api('/api/datasets/' + m.id, { method: 'PATCH', json: { unit: $('mUnit').value, crs: $('mCrs').value || undefined } }); toast('Saved'); infoView(); } catch (e) { toast(e.message); } };
    $('mUnit').onchange = save; $('mCrs').onchange = save;
    const del = document.createElement('button'); del.className = 'ghost'; del.textContent = 'Delete dataset';
    del.onclick = async () => { if (!confirm(`Delete "${m.name}" and its results?`)) return; await api('/api/datasets/' + m.id, { method: 'DELETE' }); state.ds = null; clearAll(); await refreshList(); showEmpty(); };
    box.appendChild(del);
    const w = (m.warnings || []);
    if (w.length) { const d = document.createElement('div'); d.className = 'warnbox'; d.textContent = w.join(' '); box.appendChild(d); }
    if (m.crs == null) { const d = document.createElement('div'); d.className = 'muted'; d.style.marginTop = '6px'; d.textContent = 'No coordinate system in the file. Volumes assume the stated units.'; box.appendChild(d); }
  }
  function showEmpty() { $('empty').hidden = false; $('infoCard').hidden = true; $('tabs').hidden = true; document.querySelectorAll('.tool').forEach(t => t.hidden = true); state.viewer.setData({ origin: [0, 0, 0], pos: new Float32Array(0) }); $('legend').hidden = true; }
  function clearAll() { state.boundary = []; state.align = []; ['boundary', 'align', 'contMinor', 'contIndex'].forEach(n => state.viewer.setOverlay(n, null)); boundaryInfo(); alignInfo(); }
  async function select(id) {
    const meta = await api('/api/datasets/' + id);
    if (!state.ds || state.ds.id !== id) clearAll();
    state.ds = meta; $('infoCard').hidden = false; $('tabs').hidden = false; $('empty').hidden = true; infoView();
    document.querySelectorAll('#dsList li').forEach((li, i) => li.classList.toggle('on', state.list[i] && state.list[i].id === id));
    showTab(document.querySelector('#tabs .on').dataset.tab);
    $('status').textContent = 'Loading points…';
    try { await loadPoints(); } catch (e) { toast(e.message); }
    $('status').textContent = '';
    ['outQA', 'outGround', 'outVolume', 'outCut', 'outContours', 'outSections'].forEach(i => $(i).innerHTML = '');
  }
  async function loadPoints() {
    const r = await api(`/api/datasets/${state.ds.id}/points?max=1200000`, { raw: true });
    const n = +r.headers.get('X-Count'), origin = r.headers.get('X-Origin').split(',').map(Number), buf = await r.arrayBuffer();
    const hasRgb = r.headers.get('X-Has-Rgb') === '1', hasCls = r.headers.get('X-Has-Class') === '1';
    let o = 0; const pos = new Float32Array(buf, o, n * 3); o += n * 12;
    const rgb = hasRgb ? new Uint8Array(buf, o, n * 3) : null; if (hasRgb) o += n * 3;
    const cls = hasCls ? new Uint8Array(buf, o, n) : null;
    state.viewer.setData({ origin, pos, rgb, cls });
    const sel = $('vColor'); sel.innerHTML = ''; const names = { elevation: 'Elevation', rgb: 'Colour', class: 'Classification' };
    state.viewer.availableModes().forEach(m => sel.add(new Option(names[m], m))); sel.value = state.viewer.mode;
    legend(); $('hud').textContent = `Showing ${fmt(n, 0)} of ${fmt(+r.headers.get('X-Total'), 0)} points (display sample; calculations use all points). Left-drag rotate, right-drag pan, wheel zoom.`;
    if (state.ds.has_classification && state.viewer.availableModes().includes('class') && state.last.colorClassOnce === state.ds.id) { sel.value = 'class'; state.viewer.setColorMode('class'); legend(); }
  }
  function legend() {
    const L = $('legend'), v = state.viewer;
    if (v.mode === 'elevation') { const [a, b] = v.elevationRange(); L.hidden = false; L.innerHTML = `<div>Elevation</div><div class="bar"></div><div class="r"><span>${fmt(a, 2)}</span><span>${fmt(b, 2)}</span></div>`; }
    else if (v.mode === 'class') { L.hidden = false; L.innerHTML = '<div><span style="color:#a0713a">●</span> Ground</div><div><span style="color:#969696">●</span> Other</div><div><span style="color:#dc3cc8">●</span> Noise</div>'; }
    else L.hidden = true;
  }

  // ---------- upload ----------
  function upload(file) {
    const msg = $('uploadMsg'); msg.className = 'msg'; msg.textContent = 'Uploading… 0%';
    const x = new XMLHttpRequest();
    x.open('POST', `/api/datasets?filename=${encodeURIComponent(file.name)}&unit=${$('upUnit').value}`);
    const h = authHeaders(); Object.keys(h).forEach(k => x.setRequestHeader(k, h[k]));
    x.upload.onprogress = e => { if (e.lengthComputable) msg.textContent = `Uploading… ${Math.round(e.loaded / e.total * 100)}%` + (e.loaded === e.total ? ' - processing' : ''); };
    x.onload = async () => {
      let j = {}; try { j = JSON.parse(x.responseText); } catch (e) { /* ignore */ }
      if (x.status === 201) { msg.className = 'msg ok'; msg.textContent = `Loaded ${fmt(j.point_count, 0)} points.`; await refreshList(j.id); }
      else { msg.className = 'msg err'; msg.textContent = (j.error && j.error.message) || `Upload failed (${x.status})`; }
    };
    x.onerror = () => { msg.className = 'msg err'; msg.textContent = 'Network error during upload.'; };
    x.send(file);
  }

  // ---------- tabs and picking ----------
  function showTab(t) {
    document.querySelectorAll('#tabs button').forEach(b => b.classList.toggle('on', b.dataset.tab === t));
    document.querySelectorAll('.tool').forEach(s => s.hidden = s.id !== 'tab-' + t);
  }
  function setPick(mode) {
    state.pick = state.pick === mode ? null : mode; const v = state.viewer; v.pickEnabled = !!state.pick;
    $('pickBoundary').classList.toggle('active', state.pick === 'boundary'); $('pickAlign').classList.toggle('active', state.pick === 'align');
    $('hud').textContent = state.pick ? 'Click points on the cloud to add vertices. Click the button again to stop.' : $('hud').textContent;
  }
  function boundaryInfo() {
    const n = state.boundary.length;
    $('boundaryInfo').textContent = n ? `${n} vertices${n >= 3 ? '' : ' (need at least 3)'}.` : 'No boundary. Click points on the cloud to outline the footprint (Pick boundary, then click), at least 3.';
    state.viewer.setOverlay('boundary', n ? { type: 'poly', pts: state.boundary, closed: n >= 3, color: '#ffd400', fill: '#ffd400' } : null);
  }
  function alignInfo() {
    const n = state.align.length; let L = 0; for (let i = 1; i < n; i++) L += Math.hypot(state.align[i][0] - state.align[i - 1][0], state.align[i][1] - state.align[i - 1][1]);
    $('alignInfo').textContent = n ? `${n} vertices, length ${fmt(L, 2)} ${U()}.` : 'No alignment. Click points along the centreline (at least 2).';
    state.viewer.setOverlay('align', n ? { type: 'poly', pts: state.align, color: '#00e0ff', closed: false } : null);
  }
  const surf = (id, cell) => ({ source: $(id).value, cell: cell && $(cell).value ? +$(cell).value : undefined });
  const polyXY = () => state.boundary.map(p => [p[0], p[1]]);

  // ---------- tools ----------
  function bind() {
    $('runQA').onclick = () => run($('runQA'), $('outQA'), async () => {
      const r = await api(`/api/datasets/${state.ds.id}/qa`, { method: 'POST' });
      resultView($('outQA'), [['Points', fmt(r.points, 0)], ['Occupied area', `${fmt(r.occupied_area, 1)} ${U(2)}`], ['Mean density', `${fmt(r.density_per_unit2, 2)} pts/${U(2)}`],
        ['Nominal spacing', `${fmt(r.nominal_spacing, 3)} ${U()}`], ['Voids in bounding box', fmt(r.void_pct, 1) + ' %'], ['Duplicate points', fmt(r.duplicate_pct, 2) + ' %'],
        ['Statistical outliers', fmt(r.outlier_pct, 2) + ' %'], ['Z (1% – 99%)', `${fmt(r.z_percentiles.p1, 2)} – ${fmt(r.z_percentiles.p99, 2)}`]].concat(
        r.classification_counts ? Object.entries(r.classification_counts).map(([k, v]) => ['Class: ' + k, fmt(v, 0)]) : []), { warnings: (r.warnings || []).concat(r.source_warnings || []), rid: r.result_id });
      const cv = document.createElement('canvas'); cv.className = 'chart'; $('outQA').appendChild(cv);
      const h = r.z_histogram, mid = h.counts.map((_, i) => (h.edges[i] + h.edges[i + 1]) / 2); chart(cv, [{ x: mid, y: h.counts, color: '#1e5eff' }]);
      const p = document.createElement('p'); p.className = 'muted'; p.textContent = 'Elevation histogram (point count per elevation band).'; $('outQA').appendChild(p);
    });
    $('runGround').onclick = () => run($('runGround'), $('outGround'), async () => {
      const r = await api(`/api/datasets/${state.ds.id}/ground`, { json: { cell: +$('gCell').value, max_window: +$('gWin').value, max_dh: +$('gDh').value, initial_dh: Math.min(0.2, +$('gDh').value), slope: +$('gSlope').value, tolerance: +$('gTol').value, remove_outliers: $('gNoise').checked } });
      resultView($('outGround'), [['Ground points', fmt(r.ground, 0)], ['Non-ground', fmt(r.non_ground, 0)], ['Ground share', fmt(r.ground_pct, 1) + ' %'], r.noise_removed ? ['Noise flagged', fmt(r.noise_removed, 0)] : null], { warnings: r.warnings, rid: r.result_id });
      const k = r.comparison;
      if (k) {
        const pc = (v, d = 2) => v == null ? '–' : fmt(v, d) + ' %';
        const cmp = document.createElement('div'); cmp.style.marginTop = '12px'; $('outGround').appendChild(cmp);
        resultView(cmp, [['Compared with the file\'s own classes', ''], ['Agreement', pc(k.agreement_pct)], ['Precision (my ground that is ground in file)', pc(k.precision_pct)], ['Recall (file ground that I kept)', pc(k.recall_pct)], ['F1', pc(k.f1_pct)],
          ['Both ground', fmt(k.both_ground, 0)], ['False ground (I add)', fmt(k.false_ground, 0)], ['Missed ground (I drop)', fmt(k.missed_ground, 0)], ['Not scored (file unclassified)', fmt(k.unscored_unclassified, 0)]]
          .concat(Object.entries(k.false_ground_by_class).slice(0, 6).map(([n, v]) => ['False ground is file class: ' + n, fmt(v, 0)])), { warnings: [] });
        if (k.map) heat(cmp, k.map, '', 'Plan view, north up. Red = I call ground where the file does not; blue = file ground that I miss. Grey/white = agree.');
      }
      state.last.colorClassOnce = state.ds.id; state.ds = await api('/api/datasets/' + state.ds.id); await loadPoints();
      $('vColor').value = 'class'; state.viewer.setColorMode('class'); legend();
    });
    $('pickBoundary').onclick = () => setPick('boundary');
    $('undoBoundary').onclick = () => { state.boundary.pop(); boundaryInfo(); };
    $('clearBoundary').onclick = () => { state.boundary = []; boundaryInfo(); };
    $('vBase').onchange = () => { };
    $('runVolume').onclick = () => run($('runVolume'), $('outVolume'), async () => {
      const type = $('vBase').value, poly = state.boundary.length >= 3 ? polyXY() : null;
      if (type !== 'elevation' && !poly) throw new Error('Pick a boundary (at least 3 points) or choose "Fixed elevation" as the base.');
      if (type === 'elevation' && $('vElev').value === '') { if (!confirm('No base elevation entered: the lowest surface point will be used, which is rarely correct. Continue?')) throw new Error('Cancelled'); }
      const base = type === 'elevation' ? { type, value: $('vElev').value === '' ? undefined : +$('vElev').value } : { type };
      const r = await api(`/api/datasets/${state.ds.id}/volume`, { json: { surface: surf('vSrc', 'vCell'), polygon: poly, base, cell: $('vCell').value ? +$('vCell').value : undefined } });
      const b = r.base || {};
      resultView($('outVolume'), [['Volume above base', `${fmt(r.volume_above_base, 2)} ${U(3)}`, true],
        r.volume_uncertainty_estimate != null ? ['Uncertainty (approx. 1σ)', `± ${fmt(r.volume_uncertainty_estimate, 1)} ${U(3)}`] : null,
        ['Volume below base', `${fmt(r.volume_below_base, 2)} ${U(3)}`], ['Plan area', `${fmt(r.plan_area, 2)} ${U(2)}`], ['Surface area (3D)', `${fmt(r.surface_area_3d, 2)} ${U(2)}`],
        r.coverage_pct != null ? ['Boundary coverage', fmt(r.coverage_pct, 1) + ' %'] : null,
        ['Base', b.elevation != null ? `level ${fmt(b.elevation, 3)}` : b.type + (b.tilt_deg != null ? `, tilt ${fmt(b.tilt_deg, 2)}°` : '')],
        b.ring_rms_about_plane != null ? ['Boundary RMS about plane', `${fmt(b.ring_rms_about_plane, 3)} ${U()}`] : null,
        r.grid_cell ? ['Grid cell', `${fmt(r.grid_cell, 3)} ${U()}`] : null, r.convergence_pct ? ['Cell-halving change', fmt(r.convergence_pct, 3) + ' %'] : null,
        ['Method', r.method]], { warnings: r.warnings, rid: r.result_id });
    });
    $('cType').onchange = () => { $('cElevL').hidden = $('cType').value !== 'elevation'; $('cDsL').hidden = $('cType').value !== 'surface'; };
    $('runCut').onclick = () => run($('runCut'), $('outCut'), async () => {
      const design = $('cType').value === 'elevation' ? { type: 'elevation', value: +$('cElev').value } : { type: 'surface', dataset_id: $('cDs').value, source: 'all' };
      if (design.type === 'elevation' && $('cElev').value === '') throw new Error('Enter the design elevation.');
      const poly = $('cUsePoly').checked && state.boundary.length >= 3 ? polyXY() : null;
      if ($('cUsePoly').checked && !poly) throw new Error('No boundary picked (Volume tab).');
      const r = await api(`/api/datasets/${state.ds.id}/cutfill`, { json: { surface: surf('cSrc', 'cCell'), design, polygon: poly, cell: $('cCell').value ? +$('cCell').value : undefined } });
      resultView($('outCut'), [['Cut (remove)', `${fmt(r.cut, 2)} ${U(3)}`, true], ['Fill (add)', `${fmt(r.fill, 2)} ${U(3)}`, true], ['Net (cut − fill)', `${fmt(r.net_cut_minus_fill, 2)} ${U(3)}  ${r.net_cut_minus_fill >= 0 ? '(surplus)' : '(shortfall)'}`],
        ['Area', `${fmt(r.area, 1)} ${U(2)}`], r.coverage_pct != null ? ['Overlap coverage', fmt(r.coverage_pct, 1) + ' %'] : null, r.grid_cell ? ['Grid cell', `${fmt(r.grid_cell, 3)} ${U()}`] : null,
        ['Method', r.method]], { warnings: r.warnings, rid: r.result_id });
      if (r.preview) heat($('outCut'), r.preview, U());
    });
    $('runContours').onclick = () => run($('runContours'), $('outContours'), async () => {
      const r = await api(`/api/datasets/${state.ds.id}/contours`, { json: { surface: surf('kSrc'), interval: +$('kInt').value, index_every: +$('kIdx').value, smooth: +$('kSm').value } });
      const mk = idx => { const pts = [], segs = []; r.lines.filter(c => c.is_index === idx).forEach(c => { const a = pts.length; c.points.forEach(p => pts.push([p[0], p[1], c.elevation])); segs.push([a, pts.length]); }); return { type: 'lines', pts, segments: segs, color: idx ? '#ffd400' : '#e8eef8', width: idx ? 2 : 1 }; };
      state.viewer.setOverlay('contMinor', mk(false)); state.viewer.setOverlay('contIndex', mk(true));
      resultView($('outContours'), [['Contour lines', fmt(r.count, 0)], ['Total length', `${fmt(r.total_length, 1)} ${U()}`], ['Interval', `${fmt(r.interval, 3)} ${U()}`], ['Surface triangles', fmt(r.surface.triangles, 0)]],
        { warnings: r.warnings, rid: r.result_id, downloads: [['Download DXF', 'dxf', 'contours.dxf'], ['Download GeoJSON', 'geojson', 'contours.geojson']] });
    });
    $('clearContours').onclick = () => { state.viewer.setOverlay('contMinor', null); state.viewer.setOverlay('contIndex', null); };

    $('pickAlign').onclick = () => setPick('align');
    $('undoAlign').onclick = () => { state.align.pop(); alignInfo(); };
    $('clearAlign').onclick = () => { state.align = []; alignInfo(); };
    const alignOK = () => { if (state.align.length < 2) throw new Error('Pick at least 2 alignment points on the cloud.'); return state.align.map(p => [p[0], p[1]]); };
    $('runProfile').onclick = () => run($('runProfile'), $('outSections'), async () => {
      const r = await api(`/api/datasets/${state.ds.id}/profile`, { json: { surface: surf('sSrc'), alignment: alignOK(), step: Math.max(+$('sSp').value / 10, 0.1), station_start: +$('sS0').value } });
      resultView($('outSections'), [['Length', `${fmt(r.length, 2)} ${U()}`], ['Coverage', fmt(r.coverage_pct, 1) + ' %']], { warnings: r.warnings, rid: r.result_id });
      chart($('chProfile'), [{ x: r.station, y: r.z, color: '#1e5eff' }]);
    });
    $('runSections').onclick = () => run($('runSections'), $('outSections'), async () => {
      const vert = $('sVert').value.split('\n').map(l => l.split(/[,;\s]+/).filter(Boolean).map(Number)).filter(a => a.length === 2 && a.every(isFinite));
      if (vert.length < 2) throw new Error('Enter the vertical design: at least two "station, elevation" lines.');
      const t = { half_width_left: +$('tWL').value, half_width_right: +$('tWR').value, crossfall_left: +$('tCL').value / 100, crossfall_right: +$('tCR').value / 100, cut_slope: +$('tCut').value, fill_slope: +$('tFill').value };
      const r = await api(`/api/datasets/${state.ds.id}/sections`, { json: { surface: surf('sSrc'), alignment: alignOK(), station_start: +$('sS0').value, spacing: +$('sSp').value, step: +$('sSt').value, vertical: vert, template: t, shrink: +$('tShr').value } });
      resultView($('outSections'), [['Total cut', `${fmt(r.total_cut, 1)} ${U(3)}`, true], ['Total fill', `${fmt(r.total_fill, 1)} ${U(3)}`, true], ['Net (cut − fill)', `${fmt(r.net_cut_minus_fill, 1)} ${U(3)}`],
        ['Fill factor', fmt(r.shrink_factor_applied_to_fill, 3)], ['Sections', fmt(r.sections.length, 0)], ['Method', r.method]], { warnings: r.warnings, rid: r.result_id, downloads: [['Download CSV', 'csv', 'sections.csv']] });
      state.sections = r.sections; const good = r.sections.map((s, i) => s.geometry ? i : -1).filter(i => i >= 0);
      state.secIdx = good; const sl = $('secSlider'); sl.max = Math.max(0, good.length - 1); sl.value = 0; $('secSliderL').hidden = !good.length; showSection();
      chart($('chMass'), [{ x: r.sections.map(s => s.station), y: r.sections.map(s => s.mass_ordinate), color: '#c0392b' }]);
    });
    $('secSlider').oninput = showSection;
    function showSection() {
      if (!state.sections || !state.secIdx || !state.secIdx.length) { $('chSection').hidden = true; return; }
      const s = state.sections[state.secIdx[+$('secSlider').value]], g = s.geometry;
      $('secLbl').textContent = `STA ${fmt(s.station, 2)}   cut ${fmt(s.cut_area, 2)} ${U(2)}   fill ${fmt(s.fill_area, 2)} ${U(2)}`;
      chart($('chSection'), [{ x: g.offset, y: g.existing, color: '#1e5eff' }, { x: g.offset, y: g.design, color: '#f08a24', width: 2 }], { vline: 0 });
    }
    $('runRoad').onclick = () => run($('runRoad'), $('outRoad'), async () => {
      const b = { speed_kmh: +$('rV').value, radius_m: +$('rR').value, e_max: +$('rE').value, f: $('rF').value ? +$('rF').value : undefined, grade: +$('rG').value, deflection_deg: +$('rD').value };
      const [mr, se, ssd, cv] = await Promise.all(['min-radius', 'superelevation', 'ssd', 'curve'].map(k => api('/api/road/' + k, { json: b })));
      resultView($('outRoad'), [['Minimum radius', `${fmt(mr.min_radius_m, 1)} m`, true], ['Friction used (f)', fmt(se.side_friction_used, 3)], ['Required e at R', fmt(se.superelevation_pct, 2) + ' %' + (se.friction_alone_sufficient ? ' (normal crown)' : '')],
        ['Stopping sight distance', `${fmt(ssd.ssd_m, 1)} m`], ['Tangent length T', `${fmt(cv.tangent_length, 2)} m`], ['Curve length L', `${fmt(cv.curve_length, 2)} m`], ['Long chord', `${fmt(cv.long_chord, 2)} m`],
        ['External E', `${fmt(cv.external, 2)} m`], ['Middle ordinate M', `${fmt(cv.middle_ordinate, 2)} m`]], { warnings: ['Verify friction limits and design constants against the standard that governs your project.'] });
    });
    document.querySelectorAll('[data-export]').forEach(b => b.onclick = () => {
      const f = b.dataset.export, base = f.split('?')[0], ext = { landxml: 'xml' }[base] || base;
      downloadAuthed(`/api/datasets/${state.ds.id}/export/${f}`, `${state.ds.name}.${ext}`).catch(e => toast(e.message));
    });
  }

  // ---------- start ----------
  window.addEventListener('DOMContentLoaded', async () => {
    const v = state.viewer = new Viewer($('gl'), $('overlay'));
    if (!v.ok) $('empty').textContent = 'WebGL is not available in this browser; the 3D view is disabled (calculations still work).';
    v.onPick = p => {
      if (state.pick === 'boundary') { state.boundary.push(p); boundaryInfo(); } else if (state.pick === 'align') { state.align.push(p); alignInfo(); }
    };
    v.onHover = p => { if (p) $('hud').textContent = `E ${p[0].toFixed(3)}   N ${p[1].toFixed(3)}   Z ${p[2].toFixed(3)} ${U()}`; };
    $('vFit').onclick = () => v.fit(); $('vTop').onclick = () => v.topView();
    $('vColor').onchange = () => { v.setColorMode($('vColor').value); legend(); };
    $('vSize').oninput = () => v.setPointSize(+$('vSize').value);
    $('tabs').onclick = e => { if (e.target.dataset.tab) { showTab(e.target.dataset.tab); if (state.pick) setPick(state.pick); } };
    const drop = $('drop'), fi = $('file');
    drop.onclick = () => fi.click(); fi.onchange = () => { if (fi.files[0]) upload(fi.files[0]); fi.value = ''; };
    ['dragover', 'dragenter'].forEach(ev => drop.addEventListener(ev, e => { e.preventDefault(); drop.classList.add('over'); }));
    ['dragleave', 'drop'].forEach(ev => drop.addEventListener(ev, e => { e.preventDefault(); drop.classList.remove('over'); }));
    drop.addEventListener('drop', e => { if (e.dataTransfer.files[0]) upload(e.dataTransfer.files[0]); });
    $('btnKey').onclick = () => { const k = prompt('API key (leave empty to clear):', LS.get('pcs_key')); if (k !== null) { LS.set('pcs_key', k.trim()); refreshList().catch(e => toast(e.message)); } };
    bind();
    try {
      const info = await api('/api/info'); $('ver').textContent = 'v' + info.version; $('fmts').textContent = info.formats.map(s => s.slice(1).toUpperCase()).join(', ') + ` (up to ${info.max_upload_mb} MB)`;
      await refreshList(); if (!state.list.length) showEmpty();
    } catch (e) { toast(e.message); showEmpty(); }
  });
})();
