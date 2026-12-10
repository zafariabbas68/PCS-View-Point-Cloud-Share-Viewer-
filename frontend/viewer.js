/* Dependency-free WebGL point cloud viewer. Z-up, coordinates are kept relative to a float64 origin. */
(function () {
  const RAMP = [[44, 62, 158], [31, 181, 199], [93, 192, 110], [240, 228, 66], [240, 138, 36], [192, 57, 43]];
  const CLASS_COL = { 0: [150, 150, 150], 1: [150, 150, 150], 2: [160, 113, 58], 3: [150, 210, 120], 4: [80, 180, 80], 5: [30, 120, 50],
    6: [215, 60, 60], 7: [220, 60, 200], 9: [60, 120, 220] };

  function ramp(t) {
    t = Math.min(1, Math.max(0, t)) * (RAMP.length - 1);
    const i = Math.min(RAMP.length - 2, Math.floor(t)), f = t - i, a = RAMP[i], b = RAMP[i + 1];
    return [a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f, a[2] + (b[2] - a[2]) * f];
  }
  const mul = (a, b) => { const o = new Float64Array(16); for (let c = 0; c < 4; c++) for (let r = 0; r < 4; r++) { let s = 0; for (let k = 0; k < 4; k++) s += a[k * 4 + r] * b[c * 4 + k]; o[c * 4 + r] = s; } return o; };
  function persp(fovy, asp, n, f) { const t = 1 / Math.tan(fovy / 2), m = new Float64Array(16); m[0] = t / asp; m[5] = t; m[10] = (f + n) / (n - f); m[11] = -1; m[14] = 2 * f * n / (n - f); return m; }
  function lookAt(e, c, u) {
    let z = [e[0] - c[0], e[1] - c[1], e[2] - c[2]]; const zl = Math.hypot(...z); z = z.map(v => v / zl);
    let x = [u[1] * z[2] - u[2] * z[1], u[2] * z[0] - u[0] * z[2], u[0] * z[1] - u[1] * z[0]]; const xl = Math.hypot(...x); x = x.map(v => v / xl);
    const y = [z[1] * x[2] - z[2] * x[1], z[2] * x[0] - z[0] * x[2], z[0] * x[1] - z[1] * x[0]];
    const m = new Float64Array(16);
    m[0] = x[0]; m[4] = x[1]; m[8] = x[2]; m[1] = y[0]; m[5] = y[1]; m[9] = y[2]; m[2] = z[0]; m[6] = z[1]; m[10] = z[2];
    m[12] = -(x[0] * e[0] + x[1] * e[1] + x[2] * e[2]); m[13] = -(y[0] * e[0] + y[1] * e[1] + y[2] * e[2]); m[14] = -(z[0] * e[0] + z[1] * e[1] + z[2] * e[2]); m[15] = 1;
    return m;
  }

  class Viewer {
    constructor(gl, overlay) {
      this.cv = gl; this.ov = overlay; this.octx = overlay.getContext('2d');
      this.gl = gl.getContext('webgl', { antialias: false, preserveDrawingBuffer: true });
      this.ok = !!this.gl;
      this.origin = [0, 0, 0]; this.n = 0; this.size = 2; this.mode = 'elevation';
      this.target = [0, 0, 0]; this.dist = 100; this.yaw = -Math.PI / 4; this.pitch = 0.7; this.radius = 100;
      this.overlays = new Map(); this.dirty = true; this.zr = [0, 1];
      this.onPick = null; this.onHover = null; this.pickEnabled = false;
      if (this.ok) this._initGL();
      this._bind();
      const loop = () => { if (this.dirty) { this.dirty = false; this._draw(); } requestAnimationFrame(loop); };
      loop();
    }
    _initGL() {
      const gl = this.gl;
      const sh = (t, s) => { const o = gl.createShader(t); gl.shaderSource(o, s); gl.compileShader(o); if (!gl.getShaderParameter(o, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(o)); return o; };
      const p = gl.createProgram();
      gl.attachShader(p, sh(gl.VERTEX_SHADER, 'attribute vec3 aPos;attribute vec3 aCol;uniform mat4 uM;uniform float uS;varying vec3 vC;void main(){gl_Position=uM*vec4(aPos,1.0);gl_PointSize=uS;vC=aCol;}'));
      gl.attachShader(p, sh(gl.FRAGMENT_SHADER, 'precision mediump float;varying vec3 vC;void main(){vec2 d=gl_PointCoord-0.5;if(dot(d,d)>0.25)discard;gl_FragColor=vec4(vC,1.0);}'));
      gl.linkProgram(p); gl.useProgram(p); this.prog = p;
      this.loc = { pos: gl.getAttribLocation(p, 'aPos'), col: gl.getAttribLocation(p, 'aCol'), m: gl.getUniformLocation(p, 'uM'), s: gl.getUniformLocation(p, 'uS') };
      this.bufP = gl.createBuffer(); this.bufC = gl.createBuffer();
      gl.enable(gl.DEPTH_TEST);
    }
    setData(d) {
      this.origin = d.origin; this.pos = d.pos; this.rgb = d.rgb; this.cls = d.cls; this.n = d.pos.length / 3;
      if (!this.n) { this.dirty = true; return; }
      const p = this.pos; let mn = [1e30, 1e30, 1e30], mx = [-1e30, -1e30, -1e30];
      for (let i = 0; i < p.length; i += 3) for (let k = 0; k < 3; k++) { const v = p[i + k]; if (v < mn[k]) mn[k] = v; if (v > mx[k]) mx[k] = v; }
      this.bmin = mn; this.bmax = mx;
      const step = Math.max(1, Math.floor(this.n / 20000)), zs = [];
      for (let i = 2; i < p.length; i += 3 * step) zs.push(p[i]);
      zs.sort((a, b) => a - b); this.zr = [zs[Math.floor(zs.length * 0.01)] ?? mn[2], zs[Math.floor(zs.length * 0.99)] ?? mx[2]];
      if (!(this.zr[1] > this.zr[0])) this.zr = [mn[2], mx[2] + 1e-6];
      if (this.gl) this.gl.bindBuffer(this.gl.ARRAY_BUFFER, this.bufP), this.gl.bufferData(this.gl.ARRAY_BUFFER, this.pos, this.gl.STATIC_DRAW);
      this.setColorMode(this.mode && this._modeAvailable(this.mode) ? this.mode : (this.rgb ? 'rgb' : 'elevation'));
      this.fit();
    }
    _modeAvailable(m) { return m === 'elevation' || (m === 'rgb' && this.rgb) || (m === 'class' && this.cls); }
    availableModes() { return ['elevation'].concat(this.rgb ? ['rgb'] : [], this.cls ? ['class'] : []); }
    setColorMode(m) {
      if (!this._modeAvailable(m)) m = 'elevation';
      this.mode = m; const c = new Uint8Array(this.n * 3), p = this.pos, zr = this.zr;
      for (let i = 0; i < this.n; i++) {
        let r, g, b;
        if (m === 'rgb') { r = this.rgb[i * 3]; g = this.rgb[i * 3 + 1]; b = this.rgb[i * 3 + 2]; }
        else if (m === 'class') { const k = CLASS_COL[this.cls[i]] || [200, 200, 0]; r = k[0]; g = k[1]; b = k[2]; }
        else { [r, g, b] = ramp((p[i * 3 + 2] - zr[0]) / (zr[1] - zr[0])); }
        c[i * 3] = r; c[i * 3 + 1] = g; c[i * 3 + 2] = b;
      }
      if (this.gl) { const gl = this.gl; gl.bindBuffer(gl.ARRAY_BUFFER, this.bufC); gl.bufferData(gl.ARRAY_BUFFER, c, gl.STATIC_DRAW); }
      this.dirty = true;
    }
    elevationRange() { return [this.zr[0] + this.origin[2], this.zr[1] + this.origin[2]]; }
    setPointSize(s) { this.size = s; this.dirty = true; }
    fit() {
      const a = this.bmin, b = this.bmax;
      this.target = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2, (a[2] + b[2]) / 2];
      this.radius = Math.max(Math.hypot(b[0] - a[0], b[1] - a[1], b[2] - a[2]) / 2, 1e-3);
      this.dist = this.radius * 2.4; this.dirty = true;
    }
    topView() { this.pitch = Math.PI / 2 - 0.0001; this.yaw = -Math.PI / 2; this.dirty = true; }
    setOverlay(name, o) { if (o) this.overlays.set(name, o); else this.overlays.delete(name); this.dirty = true; }
    _mats() {
      const w = this.cv.width, h = this.cv.height, cp = Math.cos(this.pitch), e = [
        this.target[0] + this.dist * cp * Math.cos(this.yaw), this.target[1] + this.dist * cp * Math.sin(this.yaw), this.target[2] + this.dist * Math.sin(this.pitch)];
      const near = Math.max(this.dist * 0.01, this.radius * 0.001), far = this.dist + this.radius * 4;
      return mul(persp(Math.PI / 4, w / h, near, far), lookAt(e, this.target, [0, 0, 1]));
    }
    resize() {
      const r = this.cv.getBoundingClientRect(), d = window.devicePixelRatio || 1;
      const w = Math.max(2, Math.round(r.width * d)), h = Math.max(2, Math.round(r.height * d));
      if (this.cv.width !== w || this.cv.height !== h) { this.cv.width = this.ov.width = w; this.cv.height = this.ov.height = h; }
      this.dirty = true;
    }
    _draw() {
      this.resize();
      const w = this.cv.width, h = this.cv.height, M = this._mats(), gl = this.gl;
      this.M = M;
      if (gl) {
        gl.viewport(0, 0, w, h); gl.clearColor(0.09, 0.1, 0.12, 1); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
        if (this.n) {
          gl.useProgram(this.prog); gl.uniformMatrix4fv(this.loc.m, false, new Float32Array(M)); gl.uniform1f(this.loc.s, this.size * (window.devicePixelRatio || 1));
          gl.bindBuffer(gl.ARRAY_BUFFER, this.bufP); gl.enableVertexAttribArray(this.loc.pos); gl.vertexAttribPointer(this.loc.pos, 3, gl.FLOAT, false, 0, 0);
          gl.bindBuffer(gl.ARRAY_BUFFER, this.bufC); gl.enableVertexAttribArray(this.loc.col); gl.vertexAttribPointer(this.loc.col, 3, gl.UNSIGNED_BYTE, true, 0, 0);
          gl.drawArrays(gl.POINTS, 0, this.n);
        }
      }
      const c = this.octx; c.clearRect(0, 0, w, h);
      const d = window.devicePixelRatio || 1;
      for (const o of this.overlays.values()) this._drawOverlay(c, o, d);
    }
    project(abs) {
      const M = this.M || this._mats(), x = abs[0] - this.origin[0], y = abs[1] - this.origin[1], z = (abs[2] ?? this.origin[2]) - this.origin[2];
      const cx = M[0] * x + M[4] * y + M[8] * z + M[12], cy = M[1] * x + M[5] * y + M[9] * z + M[13], cw = M[3] * x + M[7] * y + M[11] * z + M[15];
      if (cw <= 1e-9) return null;
      return [(cx / cw * 0.5 + 0.5) * this.cv.width, (1 - (cy / cw * 0.5 + 0.5)) * this.cv.height];
    }
    _drawOverlay(c, o, d) {
      const z0 = this.target[2] + this.origin[2];
      const pts = o.pts.map(p => this.project([p[0], p[1], p.length > 2 && o.useZ !== false ? p[2] : (o.z ?? z0)]));
      c.save(); c.strokeStyle = o.color || '#ffd400'; c.fillStyle = o.fill || o.color || '#ffd400'; c.lineWidth = (o.width || 2) * d; c.lineJoin = 'round';
      if (o.type === 'lines') {  // o.breaks: array of index ranges [[start,end),...]
        for (const [a, b] of o.segments || [[0, pts.length]]) {
          c.beginPath(); let pen = false;
          for (let i = a; i < b; i++) { const p = pts[i]; if (!p) { pen = false; continue; } if (!pen) { c.moveTo(p[0], p[1]); pen = true; } else c.lineTo(p[0], p[1]); }
          c.stroke();
        }
      } else {
        c.beginPath(); let pen = false;
        pts.forEach(p => { if (!p) return; if (!pen) { c.moveTo(p[0], p[1]); pen = true; } else c.lineTo(p[0], p[1]); });
        if (o.closed && pen) c.closePath(); c.stroke();
        if (o.closed && o.fill) { c.globalAlpha = 0.15; c.fill(); c.globalAlpha = 1; }
        if (o.handles !== false) pts.forEach(p => { if (p) { c.beginPath(); c.arc(p[0], p[1], 4 * d, 0, 7); c.fill(); } });
      }
      c.restore();
    }
    pick(clientX, clientY, maxPx = 14) {
      if (!this.n) return null;
      const r = this.cv.getBoundingClientRect(), d = window.devicePixelRatio || 1;
      const sx = (clientX - r.left) * d, sy = (clientY - r.top) * d, M = this.M || this._mats(), p = this.pos, W = this.cv.width, H = this.cv.height;
      let best = -1, bs = (maxPx * d) ** 2;
      const step = this.n > 1.5e6 ? 2 : 1;
      for (let i = 0; i < this.n; i += step) {
        const x = p[i * 3], y = p[i * 3 + 1], z = p[i * 3 + 2];
        const cw = M[3] * x + M[7] * y + M[11] * z + M[15]; if (cw <= 0) continue;
        const px = ((M[0] * x + M[4] * y + M[8] * z + M[12]) / cw * 0.5 + 0.5) * W, py = (1 - ((M[1] * x + M[5] * y + M[9] * z + M[13]) / cw * 0.5 + 0.5)) * H;
        const dd = (px - sx) ** 2 + (py - sy) ** 2;
        if (dd > (maxPx * d) ** 2) continue;
        const score = dd + 16 * d * d * (cw / this.dist);      // nearest on screen; among ties prefer nearer to the camera
        if (score < bs || best < 0) { bs = score; best = i; }
      }
      if (best < 0) return null;
      return [p[best * 3] + this.origin[0], p[best * 3 + 1] + this.origin[1], p[best * 3 + 2] + this.origin[2]];
    }
    _bind() {
      const el = this.ov; let drag = null;
      el.addEventListener('contextmenu', e => e.preventDefault());
      el.addEventListener('mousedown', e => { drag = { x: e.clientX, y: e.clientY, sx: e.clientX, sy: e.clientY, pan: e.button === 2 || e.shiftKey || e.button === 1, moved: false }; });
      window.addEventListener('mouseup', e => {
        if (drag && !drag.moved && e.button === 0 && !drag.pan && this.onPick && this.pickEnabled) { const p = this.pick(e.clientX, e.clientY); if (p) this.onPick(p); }
        drag = null;
      });
      window.addEventListener('mousemove', e => {
        if (drag) {
          const dx = e.clientX - drag.x, dy = e.clientY - drag.y; drag.x = e.clientX; drag.y = e.clientY;
          if (Math.hypot(e.clientX - drag.sx, e.clientY - drag.sy) > 4) drag.moved = true;
          if (!drag.moved) return;
          if (drag.pan) {
            const r = this.cv.getBoundingClientRect(), k = 2 * this.dist * Math.tan(Math.PI / 8) / r.height;
            const sp = Math.sin(this.pitch), cp = Math.cos(this.pitch), ca = Math.cos(this.yaw), sa = Math.sin(this.yaw);
            const right = [-sa, ca, 0], up = [-sp * ca, -sp * sa, cp];          // camera basis in world space
            for (let i = 0; i < 3; i++) this.target[i] += (-dx * right[i] + dy * up[i]) * k;
          } else { this.yaw -= dx * 0.005; this.pitch = Math.max(-1.55, Math.min(Math.PI / 2 - 0.0001, this.pitch + dy * 0.005)); }
          this.dirty = true;
        } else if (this.onHover && e.target === el && this.n && !this._hoverBusy) {
          this._hoverBusy = true; const x = e.clientX, y = e.clientY;
          setTimeout(() => { this._hoverBusy = false; const r = this.cv.getBoundingClientRect(); if (x >= r.left && x <= r.right && y >= r.top && y <= r.bottom) this.onHover(this.pick(x, y, 20)); }, 60);
        }
      });
      el.addEventListener('wheel', e => { e.preventDefault(); this.dist = Math.min(this.radius * 50, Math.max(this.radius * 0.001, this.dist * Math.exp(e.deltaY * 0.0012))); this.dirty = true; }, { passive: false });
      window.addEventListener('resize', () => { this.dirty = true; });
    }
  }
  window.Viewer = Viewer; window.rampColor = ramp;
})();
