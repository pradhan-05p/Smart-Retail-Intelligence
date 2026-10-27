/**
 * WebGL renderer for the OLAP cube (Three.js r128, vendored).
 *
 * Draw calls are constant regardless of the cube size:
 *   solid  InstancedMesh  opaque LIT / TOTAL cubes
 *   glass  InstancedMesh  translucent CONTEXT cubes and anything fading in or out
 *   edges  instanced LineSegments (custom shader) for outlines, including GHOST cells
 *   frames LineSegments   slice plane / dice block boundaries
 *   guides LineSegments   axis rulers
 * Labels are HTML elements positioned only when the camera moves or a transition runs.
 *
 * The scene itself comes from OlapCore.layoutScene(state, result); this module only
 * animates between scenes (OlapCore.planTransition) and always ends on the exact target
 * coordinates. Rendering is on demand and stops entirely while the tab is hidden.
 */
(function (root) {
  'use strict';

  const Core = root.OlapCore;
  const BOX_EDGES = new Float32Array([
    -0.5, -0.5, -0.5, 0.5, -0.5, -0.5, 0.5, -0.5, -0.5, 0.5, 0.5, -0.5, 0.5, 0.5, -0.5, -0.5, 0.5, -0.5,
    -0.5, 0.5, -0.5, -0.5, -0.5, -0.5, -0.5, -0.5, 0.5, 0.5, -0.5, 0.5, 0.5, -0.5, 0.5, 0.5, 0.5, 0.5,
    0.5, 0.5, 0.5, -0.5, 0.5, 0.5, -0.5, 0.5, 0.5, -0.5, -0.5, 0.5, -0.5, -0.5, -0.5, -0.5, -0.5, 0.5,
    0.5, -0.5, -0.5, 0.5, -0.5, 0.5, 0.5, 0.5, -0.5, 0.5, 0.5, 0.5, -0.5, 0.5, -0.5, -0.5, 0.5, 0.5,
  ]);
  const GUIDE_COLORS = [[0.94, 0.45, 0.45], [0.37, 0.80, 0.60], [0.38, 0.72, 0.90]];

  const EDGE_VS = `
    attribute vec3 iOffset; attribute vec3 iScale; attribute vec3 iColor; attribute float iOpacity;
    varying vec3 vColor; varying float vOpacity;
    void main() {
      vColor = iColor; vOpacity = iOpacity;
      gl_Position = projectionMatrix * modelViewMatrix * vec4(position * iScale + iOffset, 1.0);
    }`;
  const EDGE_FS = `
    varying vec3 vColor; varying float vOpacity;
    void main() { if (vOpacity < 0.004) discard; gl_FragColor = vec4(vColor, vOpacity); }`;

  function webglAvailable() {
    try {
      const c = document.createElement('canvas');
      return Boolean(root.WebGLRenderingContext && (c.getContext('webgl2') || c.getContext('webgl')));
    } catch (_) { return false; }
  }

  class CubeRenderer {
    constructor(host, overlay, handlers) {
      this.host = host;
      this.overlay = overlay;
      this.handlers = handlers || {};
      this.ok = false;
      this.visible = false;
      this.raf = null;
      this.idleFrames = 0;
      this.dirty = true;
      this.scene3d = null;
      this.target = null;            // the scene we are animating to (or showing)
      this.display = new Map();      // id -> props currently on screen
      this.anim = null;              // {plan, start}
      this.capacity = { solid: 0, glass: 0, edges: 0 };
      this.labelEls = new Map();
      this.hovered = null;
      this.pointer = null;
      this.frameTimes = [];
      this.workTimes = [];
      this.lastFrame = 0;
      this.fitted = false;
      this._listeners = [];
      this._loop = this._loop.bind(this);
    }

    init() {
      if (typeof THREE === 'undefined' || !webglAvailable()) return false;
      const w = Math.max(this.host.clientWidth, 320);
      const h = Math.max(this.host.clientHeight, 240);
      try {
        this.renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false, powerPreference: 'high-performance' });
      } catch (_) {
        return false;
      }
      this.renderer.setPixelRatio(Math.min(root.devicePixelRatio || 1, 2));
      this.renderer.setSize(w, h);
      this.renderer.setClearColor(0x0b1220, 1);
      this.renderer.domElement.setAttribute('aria-hidden', 'true');
      this.renderer.domElement.style.display = 'block';
      this.host.appendChild(this.renderer.domElement);

      this.scene3d = new THREE.Scene();
      this.camera = new THREE.PerspectiveCamera(38, w / h, 0.1, 500);
      this.camera.position.set(14, 11, 17);
      this.controls = new THREE.OrbitControls(this.camera, this.renderer.domElement);
      // Left-drag rotates, right-drag pans, middle-drag and pinch dolly. The mouse wheel is handled by
      // _wheel: the vendored wheel zooms a fixed step per event, so trackpads jump. min/maxDistance
      // (set per scene in fitView) bound every zoom path so the camera never enters or loses the cube.
      this.controls.mouseButtons = { LEFT: THREE.MOUSE.ROTATE, MIDDLE: THREE.MOUSE.DOLLY, RIGHT: THREE.MOUSE.PAN };
      this.controls.minDistance = 1;
      this.controls.maxDistance = 200;
      this.renderer.domElement.style.touchAction = 'none'; // touch/pen drags must not scroll the page
      this.controls.enableDamping = true;
      this.controls.dampingFactor = 0.09;
      this.controls.screenSpacePanning = true;
      this.controls.addEventListener('change', () => this.wake());
      this.controls.addEventListener('start', () => { this.dragging = true; this.userMoved = true; this.wake(); });
      this.controls.addEventListener('end', () => { this.dragging = false; });

      this.scene3d.add(new THREE.AmbientLight(0xffffff, 0.62));
      const key = new THREE.DirectionalLight(0xffffff, 0.55);
      key.position.set(18, 26, 14);
      this.scene3d.add(key);
      const fill = new THREE.DirectionalLight(0xffffff, 0.18);
      fill.position.set(-16, -8, -12);
      this.scene3d.add(fill);

      this.boxGeometry = new THREE.BoxGeometry(1, 1, 1);
      this.solidMaterial = new THREE.MeshLambertMaterial({ color: 0xffffff });
      this.glassMaterial = new THREE.MeshLambertMaterial({ color: 0xffffff, transparent: true, depthWrite: false });
      this.glassMaterial.onBeforeCompile = (shader) => {
        shader.vertexShader = shader.vertexShader
          .replace('#include <common>', '#include <common>\nattribute float iOpacity;\nvarying float vIOpacity;')
          .replace('#include <begin_vertex>', '#include <begin_vertex>\nvIOpacity = iOpacity;');
        shader.fragmentShader = shader.fragmentShader
          .replace('#include <common>', '#include <common>\nvarying float vIOpacity;')
          .replace('vec4 diffuseColor = vec4( diffuse, opacity );', 'vec4 diffuseColor = vec4( diffuse, opacity * vIOpacity );');
      };
      this.edgeMaterial = new THREE.ShaderMaterial({ vertexShader: EDGE_VS, fragmentShader: EDGE_FS, transparent: true, depthWrite: false });
      this.frameMaterial = new THREE.LineBasicMaterial({ color: 0xf1f5f9, transparent: true, opacity: 0.95, depthWrite: false });
      this.slotMaterial = new THREE.LineBasicMaterial({ color: 0x64748b, transparent: true, opacity: 0.55, depthWrite: false });
      this.guideMaterial = new THREE.LineBasicMaterial({ vertexColors: true, transparent: true, opacity: 0.9 });

      this._ensureCapacity(256);
      this.frames = new THREE.Group();
      this.scene3d.add(this.frames);
      this.guides = null;

      this._on(this.renderer.domElement, 'pointerdown', e => this._pointerDown(e));
      this._on(this.renderer.domElement, 'pointerup', e => this._pointerUp(e));
      this._on(this.renderer.domElement, 'pointermove', e => this._pointerMove(e));
      this._on(this.renderer.domElement, 'pointerleave', () => this._setHover(null, null));
      // Capture on the host so this runs before (and stops) the vendored wheel listener on the canvas.
      this._on(this.host, 'wheel', e => this._wheel(e), { passive: false, capture: true });
      this._on(document, 'visibilitychange', () => { if (!document.hidden) this.wake(); });
      this._on(this.renderer.domElement, 'webglcontextlost', e => {
        e.preventDefault();
        this.ok = false;
        if (this.handlers.onContextLost) this.handlers.onContextLost();
      });
      if (root.ResizeObserver) {
        this.resizeObserver = new ResizeObserver(() => this.resize());
        this.resizeObserver.observe(this.host);
      }
      this.ok = true;
      return true;
    }

    _on(target, type, fn, opts) {
      target.addEventListener(type, fn, opts);
      this._listeners.push([target, type, fn, opts]);
    }

    // ── buffers ──────────────────────────────────────────────────────────────

    _makeInstanced(kind, capacity) {
      const geometry = this.boxGeometry.clone();
      const material = kind === 'solid' ? this.solidMaterial : this.glassMaterial;
      const mesh = new THREE.InstancedMesh(geometry, material, capacity);
      mesh.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
      mesh.instanceColor = new THREE.InstancedBufferAttribute(new Float32Array(capacity * 3), 3);
      mesh.instanceColor.setUsage(THREE.DynamicDrawUsage);
      if (kind === 'glass') {
        const op = new THREE.InstancedBufferAttribute(new Float32Array(capacity), 1);
        op.setUsage(THREE.DynamicDrawUsage);
        geometry.setAttribute('iOpacity', op);
        mesh.renderOrder = 1;
      }
      mesh.count = 0;
      mesh.frustumCulled = false;
      return mesh;
    }

    _makeEdges(capacity) {
      const g = new THREE.InstancedBufferGeometry();
      g.setAttribute('position', new THREE.BufferAttribute(BOX_EDGES, 3));
      const attr = (n) => {
        const a = new THREE.InstancedBufferAttribute(new Float32Array(capacity * n), n);
        a.setUsage(THREE.DynamicDrawUsage);
        return a;
      };
      g.setAttribute('iOffset', attr(3));
      g.setAttribute('iScale', attr(3));
      g.setAttribute('iColor', attr(3));
      g.setAttribute('iOpacity', attr(1));
      g.instanceCount = 0;
      const lines = new THREE.LineSegments(g, this.edgeMaterial);
      lines.frustumCulled = false;
      lines.renderOrder = 2;
      return lines;
    }

    _ensureCapacity(n) {
      const need = Math.max(256, Math.ceil(n * 1.25));
      for (const kind of ['solid', 'glass']) {
        if (this.capacity[kind] >= n) continue;
        if (this[kind]) { this.scene3d.remove(this[kind]); this[kind].geometry.dispose(); this[kind].dispose && this[kind].dispose(); }
        this[kind] = this._makeInstanced(kind, need);
        this.scene3d.add(this[kind]);
        this.capacity[kind] = need;
      }
      if (this.capacity.edges < n) {
        if (this.edges) { this.scene3d.remove(this.edges); this.edges.geometry.dispose(); }
        this.edges = this._makeEdges(need);
        this.scene3d.add(this.edges);
        this.capacity.edges = need;
      }
    }

    _writeAll(entries) {
      // entries: [{props, solid}] already sampled
      const solid = this.solid;
      const glass = this.glass;
      const sm = solid.instanceMatrix.array;
      const sc = solid.instanceColor.array;
      const gm = glass.instanceMatrix.array;
      const gc = glass.instanceColor.array;
      const go = glass.geometry.getAttribute('iOpacity').array;
      const eg = this.edges.geometry;
      const eo = eg.getAttribute('iOffset').array;
      const es = eg.getAttribute('iScale').array;
      const ec = eg.getAttribute('iColor').array;
      const ea = eg.getAttribute('iOpacity').array;
      let ns = 0;
      let ng = 0;
      let ne = 0;
      for (const { props: p, solid: isSolid } of entries) {
        const [x, y, z] = p.position;
        const [sx, sy, sz] = p.size;
        if (p.opacity > 0.004) {
          let m;
          let c;
          let i;
          if (isSolid && p.opacity >= 0.999) { m = sm; c = sc; i = ns; ns += 1; } else { m = gm; c = gc; i = ng; go[ng] = p.opacity; ng += 1; }
          const o = i * 16;
          m[o] = sx; m[o + 1] = 0; m[o + 2] = 0; m[o + 3] = 0;
          m[o + 4] = 0; m[o + 5] = sy; m[o + 6] = 0; m[o + 7] = 0;
          m[o + 8] = 0; m[o + 9] = 0; m[o + 10] = sz; m[o + 11] = 0;
          m[o + 12] = x; m[o + 13] = y; m[o + 14] = z; m[o + 15] = 1;
          c[i * 3] = p.color[0]; c[i * 3 + 1] = p.color[1]; c[i * 3 + 2] = p.color[2];
        }
        if (p.outlineOpacity > 0.004) {
          eo[ne * 3] = x; eo[ne * 3 + 1] = y; eo[ne * 3 + 2] = z;
          es[ne * 3] = sx * 1.002; es[ne * 3 + 1] = sy * 1.002; es[ne * 3 + 2] = sz * 1.002;
          ec[ne * 3] = p.outline[0]; ec[ne * 3 + 1] = p.outline[1]; ec[ne * 3 + 2] = p.outline[2];
          ea[ne] = p.outlineOpacity;
          ne += 1;
        }
      }
      solid.count = ns;
      glass.count = ng;
      eg.instanceCount = ne;
      solid.instanceMatrix.needsUpdate = true;
      solid.instanceColor.needsUpdate = true;
      glass.instanceMatrix.needsUpdate = true;
      glass.instanceColor.needsUpdate = true;
      glass.geometry.getAttribute('iOpacity').needsUpdate = true;
      for (const name of ['iOffset', 'iScale', 'iColor', 'iOpacity']) eg.getAttribute(name).needsUpdate = true;
      this.counts = { solid: ns, glass: ng, edges: ne };
    }

    // ── scenes & transitions ─────────────────────────────────────────────────

    setScene(scene, hint) {
      if (!this.ok) return;
      const interrupted = Boolean(this.anim);
      if (interrupted) this._sampleInto(this.display, performance.now()); // continue from what is on screen
      const plan = Core.planTransition(this.display, this.target, scene, { ...(hint || {}), interrupted });
      this.prevTarget = this.target;
      this.target = scene;
      this._ensureCapacity(plan.items.length);
      this._rebuildStatic(scene);
      this._buildLabels(scene);
      const instant = this.display.size === 0 || (hint && hint.instant) || root.matchMedia && root.matchMedia('(prefers-reduced-motion: reduce)').matches;
      this.anim = { plan, start: performance.now(), duration: instant ? 0 : plan.duration };
      this._setHover(null, null);
      if (!this.fitted) { this.resize(); this.fitView(); this.fitted = true; this.userMoved = false; }
      this.wake();
    }

    _sampleInto(map, now) {
      if (!this.anim) return;
      const t = this.anim.duration ? Math.min(1, (now - this.anim.start) / this.anim.duration) : 1;
      map.clear();
      for (const s of Core.sampleTransition(this.anim.plan, t)) if (!s.exit || t < 1) map.set(s.id, s.props);
    }

    _step(now) {
      const { plan, start, duration } = this.anim;
      const t = duration ? Math.min(1, (now - start) / duration) : 1;
      const entries = [];
      for (const item of plan.items) {
        const props = Core.sampleItem(item, t);
        entries.push({ props, solid: item.from.opacity >= 0.999 && item.to.opacity >= 0.999 });
      }
      this._writeAll(entries);
      if (t >= 1) {
        this.display = new Map();
        for (const inst of this.target.instances) {
          if (inst.role === Core.ROLES.HIDDEN) continue;
          this.display.set(inst.id, { position: inst.position.slice(), size: inst.size.slice(), color: inst.color.slice(),
            opacity: inst.opacity, outline: inst.outline.slice(), outlineOpacity: inst.outlineOpacity });
        }
        // exact final write from the target scene (no residue from interpolation)
        this._writeAll(this.target.instances.filter(i => i.role !== Core.ROLES.HIDDEN)
          .map(i => ({ props: this.display.get(i.id), solid: true })));
        this.anim = null;
        if (this.handlers.onSettled) this.handlers.onSettled();
        return false;
      }
      return true;
    }

    _rebuildStatic(scene) {
      for (const child of [...this.frames.children]) {
        this.frames.remove(child);
        child.geometry.dispose();
      }
      for (const f of scene.frames) {
        const { min, max } = f;
        const pos = [];
        const corners = [];
        for (let i = 0; i < 8; i += 1) corners.push([i & 1 ? max[0] : min[0], i & 2 ? max[1] : min[1], i & 4 ? max[2] : min[2]]);
        [[0, 1], [2, 3], [4, 5], [6, 7], [0, 2], [1, 3], [4, 6], [5, 7], [0, 4], [1, 5], [2, 6], [3, 7]]
          .forEach(([a, b]) => pos.push(...corners[a], ...corners[b]));
        const g = new THREE.BufferGeometry();
        g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
        const line = new THREE.LineSegments(g, f.kind === 'slot' ? this.slotMaterial : this.frameMaterial);
        line.renderOrder = 3;
        this.frames.add(line);
      }
      if (this.guides) { this.scene3d.remove(this.guides); this.guides.geometry.dispose(); }
      const pos = [];
      const col = [];
      for (const g of scene.guides) {
        pos.push(...g.from, ...g.to);
        const c = GUIDE_COLORS[g.dim];
        col.push(...c, ...c);
      }
      const geo = new THREE.BufferGeometry();
      geo.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
      geo.setAttribute('color', new THREE.Float32BufferAttribute(col, 3));
      this.guides = new THREE.LineSegments(geo, this.guideMaterial);
      this.scene3d.add(this.guides);
    }

    // ── labels ───────────────────────────────────────────────────────────────

    _buildLabels(scene) {
      const keep = new Set();
      for (const l of scene.labels) {
        const key = `${l.axis}|${l.id}`;
        keep.add(key);
        let el = this.labelEls.get(key);
        if (!el) {
          el = document.createElement('div');
          el.className = 'olap-label';
          this.overlay.appendChild(el);
          this.labelEls.set(key, el);
        }
        if (el.textContent !== l.text) { el.textContent = l.text; el._size = null; }
        el.dataset.kind = l.kind;
        el.dataset.dim = String(l.dim);
        el._label = l;
        el._priority = l.kind === 'title' ? 0 : (l.kind === 'total' ? 1 : 2);
      }
      for (const [key, el] of this.labelEls) {
        if (!keep.has(key)) { el.remove(); this.labelEls.delete(key); }
      }
      this._labelOrder = [...this.labelEls.values()].sort((a, b) => a._priority - b._priority);
      // Measure every new label in one read pass (a single layout), never interleaved with writes.
      for (const el of this._labelOrder) if (!el._size) el._size = [el.offsetWidth || 60, el.offsetHeight || 14];
    }

    _placeLabels() {
      if (!this.target) return;
      const w = this.host.clientWidth;
      const h = this.host.clientHeight;
      const v = new THREE.Vector3();
      const placed = [];
      const cam = this.camera.position.toArray();
      for (const el of this._labelOrder || []) {
        const p = Core.labelAnchor(el._label, this.target.bounds, cam);
        v.set(p[0], p[1], p[2]).project(this.camera);
        let visible = v.z < 1 && v.z > -1 && Math.abs(v.x) < 1.1 && Math.abs(v.y) < 1.1;
        let x = ((v.x + 1) / 2) * w;
        let y = ((1 - v.y) / 2) * h;
        if (visible) {
          if (!el._size) el._size = [60, 14]; // measured in _buildLabels; never read layout while writing
          // keep the whole label inside the canvas
          x = Math.min(Math.max(x, el._size[0] / 2 + 4), w - el._size[0] / 2 - 4);
          y = Math.min(Math.max(y, el._size[1] / 2 + 2), h - el._size[1] / 2 - 2);
          // Declutter: skip a label that would overlap one already placed (titles and totals win).
          const r = [x - el._size[0] / 2 - 2, y - el._size[1] / 2 - 1, x + el._size[0] / 2 + 2, y + el._size[1] / 2 + 1];
          if (placed.some(q => r[0] < q[2] && r[2] > q[0] && r[1] < q[3] && r[3] > q[1])) visible = false;
          else placed.push(r);
        }
        el.style.visibility = visible ? 'visible' : 'hidden';
        if (visible) el.style.transform = `translate(${x}px, ${y}px) translate(-50%, -50%)`;
      }
    }

    // ── camera, loop, picking ────────────────────────────────────────────────

    fitView() {
      if (!this.ok || !this.target) return;
      const b = this.target.bounds;
      // Bounding sphere of the cube plus its labels, fitted into the narrower of the two FOVs.
      const ext = [0, 1, 2].map(d => b.max[d] - b.min[d] + 2.4);
      const r = Math.max(3, 0.5 * Math.hypot(ext[0], ext[1], ext[2]));
      const vfov = (this.camera.fov * Math.PI) / 180;
      const hfov = 2 * Math.atan(Math.tan(vfov / 2) * this.camera.aspect);
      const dir = new THREE.Vector3(0.95, 0.72, 1.18).normalize();
      const dist = (r / Math.sin(Math.min(vfov, hfov) / 2)) * 0.92;
      this.controls.target.set(b.center[0], b.center[1], b.center[2]);
      this.camera.position.set(b.center[0] + dir.x * dist, b.center[1] + dir.y * dist, b.center[2] + dir.z * dist);
      // Zoom range: in to just outside the cube's corners (so the camera never enters it while orbiting
      // the centre), out to 2.5x the fitted distance (always inside the far plane). After a pan the
      // pivot moves with the target, so the user can still get close to any cell.
      this.controls.minDistance = 0.5 * Math.hypot(b.max[0] - b.min[0], b.max[1] - b.min[1], b.max[2] - b.min[2]) + 1;
      this.controls.maxDistance = dist * 2.5;
      this.camera.near = 0.1;
      this.camera.far = dist * 6 + 50;
      this.camera.updateProjectionMatrix();
      this.controls.update();
      this.dirty = true;
      this.wake();
    }

    resize() {
      if (!this.ok) return;
      const w = this.host.clientWidth;
      const h = this.host.clientHeight;
      if (!w || !h) return;
      const changed = Math.abs(this.camera.aspect - w / h) > 1e-6;
      this.camera.aspect = w / h;
      this.camera.updateProjectionMatrix();
      this.renderer.setSize(w, h);
      // Until the user moves the camera, keep the initial framing correct for the real viewport size.
      if (changed && this.fitted && !this.userMoved) this.fitView();
      this.dirty = true;
      this.wake();
    }

    setVisible(visible) {
      this.visible = Boolean(visible);
      if (this.visible) { this.resize(); this.wake(); } else if (this.raf) { cancelAnimationFrame(this.raf); this.raf = null; }
    }

    wake() {
      this.idleFrames = 0;
      if (this.ok && this.visible && !document.hidden && !this.raf) this.raf = requestAnimationFrame(this._loop);
    }

    _loop(now) {
      this.raf = null;
      if (!this.ok || !this.visible || document.hidden) return;
      const work0 = performance.now();
      const moved = this.controls.update();
      const wasAnimating = Boolean(this.anim);
      const animating = this.anim ? this._step(now) : false;
      if (moved || animating || wasAnimating || this.dirty) {
        this._placeLabels();
        this.renderer.render(this.scene3d, this.camera);
        if (wasAnimating) {
          // frame interval (vsync-bound) and the CPU time this frame actually needed
          if (this.lastFrame) this.frameTimes.push(now - this.lastFrame);
          this.workTimes.push(performance.now() - work0);
          if (this.frameTimes.length > 600) this.frameTimes.shift();
          if (this.workTimes.length > 600) this.workTimes.shift();
        }
        this.lastFrame = now;
        this.dirty = false;
        this.idleFrames = 0;
      } else {
        this.lastFrame = 0;
        this.idleFrames += 1;
      }
      if (this.pointer && !this.anim && !this.dragging) this._hoverAt(this.pointer.x, this.pointer.y, this.pointer.clientX, this.pointer.clientY);
      if (this.idleFrames < 30) this.raf = requestAnimationFrame(this._loop);
    }

    _ray(px, py) {
      const rect = this.renderer.domElement.getBoundingClientRect();
      const ndc = new THREE.Vector2(((px - rect.left) / rect.width) * 2 - 1, -((py - rect.top) / rect.height) * 2 + 1);
      const rc = new THREE.Raycaster();
      rc.setFromCamera(ndc, this.camera);
      return { origin: rc.ray.origin.toArray(), dir: rc.ray.direction.toArray(), rect };
    }

    _hoverAt(px, py, clientX, clientY) {
      this.pointer = null;
      if (!this.target) return;
      const { origin, dir, rect } = this._ray(clientX, clientY);
      const inst = Core.pick(this.target, origin, dir);
      this._setHover(inst, inst ? { x: clientX - rect.left, y: clientY - rect.top, w: rect.width, h: rect.height } : null);
    }

    _setHover(inst, at) {
      const id = inst ? inst.id : null;
      if (id !== (this.hovered && this.hovered.id) || at) {
        this.hovered = inst;
        if (this.handlers.onHover) this.handlers.onHover(inst, at);
      }
      this.renderer && (this.renderer.domElement.style.cursor = inst && inst.interactive ? 'pointer' : 'grab');
    }

    _pointerMove(e) {
      if (this.anim || (e.buttons & 1)) return;
      this.pointer = { x: e.offsetX, y: e.offsetY, clientX: e.clientX, clientY: e.clientY };
      this.wake();
    }

    _wheel(e) {
      e.preventDefault(); // the wheel zooms the cube, never scrolls the page
      e.stopPropagation();
      if (!this.ok) return;
      // Proportional to the scroll amount: ~10% per mouse notch, smooth on trackpads.
      const px = e.deltaY * (e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? 400 : 1);
      const scale = Math.exp(Math.max(-100, Math.min(100, px)) * 0.001);
      const c = this.controls;
      const offset = this.camera.position.clone().sub(c.target);
      offset.setLength(Math.min(c.maxDistance, Math.max(c.minDistance, offset.length() * scale)));
      this.camera.position.copy(this.controls.target).add(offset);
      this.userMoved = true;
      this.controls.update();
      this.dirty = true;
      this.wake();
    }

    _pointerDown(e) {
      this.down = { x: e.clientX, y: e.clientY, t: performance.now(), button: e.button };
    }

    _pointerUp(e) {
      const d = this.down;
      this.down = null;
      if (!d || d.button !== 0 || e.button !== 0) return;
      const moved = Math.hypot(e.clientX - d.x, e.clientY - d.y);
      if (moved > 6 || performance.now() - d.t > 650 || this.anim || !this.target) return;
      const { origin, dir } = this._ray(e.clientX, e.clientY);
      const inst = Core.pick(this.target, origin, dir);
      if (inst && inst.interactive) { if (this.handlers.onClick) this.handlers.onClick(inst); } else if (!inst && this.handlers.onEmptyClick) this.handlers.onEmptyClick();
    }

    clear() {
      this.target = null;
      this.prevTarget = null;
      this.display = new Map();
      this.anim = null;
      this.fitted = false;
      if (!this.ok) return;
      this._writeAll([]);
      for (const el of this.labelEls.values()) el.remove();
      this.labelEls.clear();
      for (const child of [...this.frames.children]) { this.frames.remove(child); child.geometry.dispose(); }
      if (this.guides) { this.scene3d.remove(this.guides); this.guides.geometry.dispose(); this.guides = null; }
      this._setHover(null, null);
      this.dirty = true;
      this.wake();
    }

    stats() {
      const info = this.ok ? this.renderer.info : null;
      const ft = this.frameTimes.slice().sort((a, b) => a - b);
      const wt = this.workTimes.slice().sort((a, b) => a - b);
      const q = (p, arr = ft) => (arr.length ? Math.round(arr[Math.min(arr.length - 1, Math.floor(p * arr.length))] * 100) / 100 : null);
      return {
        ok: this.ok,
        animating: Boolean(this.anim),
        running: Boolean(this.raf),
        counts: this.counts || { solid: 0, glass: 0, edges: 0 },
        capacity: { ...this.capacity },
        labels: this.labelEls.size,
        frames: this.frames ? this.frames.children.length : 0,
        geometries: info ? info.memory.geometries : 0,
        textures: info ? info.memory.textures : 0,
        programs: info && info.programs ? info.programs.length : 0,
        drawCalls: info ? info.render.calls : 0,
        frameMs: { samples: ft.length, p50: q(0.5), p95: q(0.95), max: ft.length ? Math.round(ft[ft.length - 1] * 100) / 100 : null },
        workMs: { samples: wt.length, p50: q(0.5, wt), p95: q(0.95, wt), max: wt.length ? Math.round(wt[wt.length - 1] * 100) / 100 : null },
        instances: this.target ? this.target.instances.length : 0,
      };
    }

    resetFrameStats() { this.frameTimes = []; this.workTimes = []; }

    displayed() {
      return new Map([...this.display].map(([id, p]) => [id, { position: p.position.slice(), size: p.size.slice(), opacity: p.opacity }]));
    }

    dispose() {
      if (this.raf) cancelAnimationFrame(this.raf);
      this.raf = null;
      for (const [target, type, fn, opts] of this._listeners) target.removeEventListener(type, fn, opts);
      this._listeners = [];
      if (this.resizeObserver) this.resizeObserver.disconnect();
      if (!this.ok) return;
      this.controls.dispose();
      for (const child of [...this.frames.children]) child.geometry.dispose();
      for (const obj of [this.solid, this.glass, this.edges, this.guides]) if (obj) obj.geometry.dispose();
      for (const m of [this.solidMaterial, this.glassMaterial, this.edgeMaterial, this.frameMaterial, this.slotMaterial, this.guideMaterial]) m.dispose();
      this.boxGeometry.dispose();
      for (const el of this.labelEls.values()) el.remove();
      this.labelEls.clear();
      this.renderer.dispose();
      this.renderer.domElement.remove();
      this.ok = false;
    }
  }

  root.OlapScene = { CubeRenderer, webglAvailable };
}(typeof self !== 'undefined' ? self : this));
