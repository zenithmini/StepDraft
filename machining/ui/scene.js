import * as T from "./vendor.js";
import { SoftwareRenderer } from "./software.js";
const { OrbitControls } = T;
const V = (...a) => new T.Vector3(...a);
const Z = V(0, 0, 1);

const axis = {
  iso: [1, -1, 1],
  top: [0, 0, 1],
  front: [0, -1, 0],
  right: [1, 0, 0],
};

export class Viewer {
  constructor(onPick, byId) {
    this.el = byId;
    this.onPick = onPick;
    this.parent = this.el("scene");
    this.world = new T.Scene();
    this.cam = new T.OrthographicCamera();
    this.cam.up.copy(Z);
    this.cam.position.set(1, -1, 1);
    try {
      const canvas = document.createElement("canvas");
      const context = canvas.getContext("webgl2", {
        antialias: true,
        alpha: true,
      });
      if (!context) throw Error("WebGL 2 unavailable");
      this.renderer = new T.WebGLRenderer({
        canvas,
        context,
        antialias: true,
        alpha: true,
      });
      this.renderer.setPixelRatio(Math.min(2, window.devicePixelRatio || 1));
      this.renderer.setClearColor(0xffffff, 0);
    } catch {
      this.renderer = new SoftwareRenderer();
    }
    const dom = this.renderer.domElement;
    this.parent.append(dom);
    this.controls = new OrbitControls(this.cam, dom);
    this.controls.minZoom = 0.14;
    this.controls.maxZoom = 16;
    this.controls.zoomToCursor = true;
    this.controls.rotateSpeed = 0.68;
    this.controls.addEventListener("change", () => this.draw());
    this.controls.addEventListener("start", () => {
      this.hidePins = true;
      this.pins();
    });
    this.controls.addEventListener("end", () => {
      this.hidePins = false;
      this.pins();
    });
    const hemi = new T.HemisphereLight(0xffffff, 0xb0c0d3, 1.75);
    hemi.position.copy(Z);
    const key = new T.DirectionalLight(0xfffdf8, 1.76);
    key.position.set(-4, -5, 8);
    const rim = new T.DirectionalLight(0xf4faff, 0.64);
    rim.position.set(4, 6, 3);
    this.world.add(hemi, key, rim);
    this.body = new T.Group();
    this.world.add(this.body);
    this.ray = new T.Raycaster();
    this.hit = [];
    this.showPins = true;
    dom.addEventListener("pointerdown", (e) => {
      this.start = [e.clientX, e.clientY];
    });
    dom.addEventListener("pointerup", (e) => {
      if (
        !this.start ||
        e.button !== 0 ||
        Math.hypot(e.clientX - this.start[0], e.clientY - this.start[1]) > 4
      )
        return;
      const f = this.pick(e);
      if (f) this.onPick(f);
    });
    dom.addEventListener("pointermove", (e) => {
      if (e.buttons || !this.data) return;
      const id = this.pick(e);
      dom.style.cursor = id ? "pointer" : "grab";
      if (id !== this.hovered) {
        this.hovered = id;
        this.shade();
      }
    });
    dom.addEventListener("pointerleave", () => {
      this.hovered = null;
      this.shade();
    });
    this.el("pins").onclick = (e) => {
      const id = e.target.closest("[data-id]")?.dataset.id;
      if (id) this.onPick(id);
    };
    new ResizeObserver(() => this.resize()).observe(this.parent);
  }

  pick(e) {
    const r = this.parent.getBoundingClientRect();
    this.ray.setFromCamera(
      {
        x: (2 * (e.clientX - r.left)) / r.width - 1,
        y: 1 - (2 * (e.clientY - r.top)) / r.height,
      },
      this.cam,
    );
    return this.ray.intersectObjects(this.hit, false)[0]?.object.userData.id;
  }

  clear() {
    this.data = null;
    this.extents = null;
    this.hit = [];
    this.anchors?.clear();
    for (const item of this.body.children) {
      item.geometry.dispose();
      item.material.dispose();
    }
    this.body.clear();
    this.renderer.clear();
    this.el("pins").replaceChildren();
    this.el("leaders").replaceChildren();
  }
  load(data, selected) {
    if (this.data) this.clear();
    this.data = data;
    this.selected = selected;
    this.hovered = null;
    this.anchors = new Map();
    const bounds = new T.Box3(V(...data.min), V(...data.max));
    this.center = bounds.getCenter(V());
    this.size = bounds.getSize(V());
    this.radius = this.size.length() * 0.5;
    this.body.position.copy(this.center).negate();
    for (const mesh of data.meshes) {
      const geom = new T.BufferGeometry();
      geom.setAttribute(
        "position",
        new T.Float32BufferAttribute(mesh.vertices, 3),
      );
      geom.setIndex(mesh.triangles);
      geom.computeVertexNormals();
      const mat = new T.MeshPhongMaterial({
        side: T.DoubleSide,
        shininess: 30,
        specular: 0x151515,
        polygonOffset: true,
        polygonOffsetFactor: 1,
        polygonOffsetUnits: 1,
      });
      const face = new T.Mesh(geom, mat);
      face.userData.id = mesh.id;
      this.hit.push(face);
      this.body.add(face);
      if (this.renderer instanceof SoftwareRenderer) continue;
      let edges;
      if (mesh.edges?.length) {
        const verts = [];
        for (const line of mesh.edges)
          for (let i = 3; i < line.length; i += 3)
            verts.push(...line.slice(i - 3, i + 3));
        edges = new T.BufferGeometry();
        edges.setAttribute("position", new T.Float32BufferAttribute(verts, 3));
      } else edges = new T.EdgesGeometry(geom, 15);
      const outline = new T.LineSegments(
        edges,
        new T.LineBasicMaterial({
          transparent: true,
          opacity: 0.46,
          color: 0x203047,
        }),
      );
      outline.userData.id = mesh.id;
      this.body.add(outline);
    }
    this.shade();
    this.orient("iso");
  }
  shade() {
    if (!this.data) return;
    const map = new Map(this.data.features.map((f) => [f.id, f]));
    for (const obj of this.body.children) {
      const f = map.get(obj.userData.id);
      const picked = f && f.id === this.selected;
      const hover = f && f.id === this.hovered;
      const mat = obj.material;
      if (obj.isMesh) {
        mat.color.set(
          (this.original ? f?.color : f?.display_color) || "#BDC9D6",
        );
        if (hover) mat.color.lerp(new T.Color(0xffffff), 0.18);
        mat.emissive.set(picked ? 0x141414 : 0x000000);
      } else {
        mat.color.set(hover ? 0x0a43d9 : picked ? 0x17294a : 0x1f3248);
        mat.opacity = hover || picked ? 0.96 : 0.46;
        obj.renderOrder = picked ? 2 : 1;
      }
    }
    this.draw();
  }
  orient(view) {
    if (!this.data) return;
    this.cam.position.set(...(axis[view] || view)).setLength(this.radius * 4);
    this.controls.target.set(0, 0, 0);
    this.cam.lookAt(0, 0, 0);
    this.cam.zoom = 1;
    this.controls.update();
    this.fit();
  }
  fit() {
    if (!this.data) return;
    this.cam.position.sub(this.controls.target).setLength(this.radius * 4);
    this.controls.target.set(0, 0, 0);
    this.cam.zoom = 1;
    this.controls.update();
    this.cam.updateMatrixWorld();
    const box = new T.Box3()
      .setFromObject(this.body)
      .applyMatrix4(this.cam.matrixWorldInverse);
    this.extents = box.getSize(V());
    this.resize();
  }
  resize() {
    this.w = this.parent.clientWidth;
    this.h = this.parent.clientHeight;
    if (!this.w || !this.h || !this.extents) return;
    const scale = Math.max(
      this.extents.x / (this.w * 0.8),
      this.extents.y / Math.max(90, this.h - 134),
    );
    Object.assign(this.cam, {
      left: (-this.w * scale) / 2,
      right: (this.w * scale) / 2,
      top: (this.h * scale) / 2,
      bottom: (-this.h * scale) / 2,
      near: 0.001 * this.radius,
      far: this.radius * 100,
    });
    this.cam.updateProjectionMatrix();
    this.renderer.setSize(this.w, this.h);
    this.draw();
  }
  zoom(by) {
    this.cam.zoom = T.MathUtils.clamp(this.cam.zoom * by, 0.14, 16);
    this.cam.updateProjectionMatrix();
    this.controls.update();
    this.draw();
  }
  draw() {
    if (!this.w || !this.extents) return;
    this.renderer.render(this.world, this.cam);
    this.pins();
  }
  pins() {
    if (!this.data || !this.w) return;
    const labels = [],
      paths = [];
    const w = this.w,
      h = this.h;
    const look = this.cam.position
      .clone()
      .sub(this.controls.target)
      .normalize();
    const project = (p) => {
      const a = p.project(this.cam);
      return [(w * (1 + a.x)) / 2, (h * (1 - a.y)) / 2];
    };
    const at = (x, y) => x >= 0 && x <= w && y >= 0 && y <= h;
    if (this.showPins && !this.hidePins) {
      const occupied = [],
        visible = [];
      const mouths = this.data.features
        .filter((f) => f.kind === "hole")
        .map((f) => {
          const dir = V(...f.axis);
          const q = V(...f.center)
            .sub(this.center)
            .addScaledVector(dir, (Math.sign(dir.dot(look)) * f.depth) / 2);
          return [
            ...project(q),
            Math.min(
              35,
              (f.diameter * w * this.cam.zoom) /
                (this.cam.right - this.cam.left) /
                2,
            ),
          ];
        });
      const fs = this.data.features
        .slice()
        .sort(
          (a, b) =>
            Number(b.id === this.selected) - Number(a.id === this.selected),
        );
      let considered = 0;
      for (const f of fs) {
        const active = f.id === this.selected;
        if (visible.length >= 24) break;
        if (!active && f.kind !== "hole" && f.process === "unknown" && !f.color)
          continue;
        if (++considered > 64) break;
        let anchor = V(...f.center).sub(this.center);
        if (f.kind === "hole") {
          const axis = V(...f.axis),
            cos = axis.dot(look);
          if (Math.abs(cos) < 0.12 || (f.hole_type === "blind" && cos < 0))
            continue;
          anchor.addScaledVector(axis, (Math.sign(cos) * f.depth) / 2);
        } else {
          if (f.normal && V(...f.normal).dot(look) < 0.06) continue;
          if (this.anchors.has(f.id)) anchor = this.anchors.get(f.id).clone();
          else {
            // A centroid can lie inside a pocket. Use a point on an actual face triangle.
            let best = -1;
            for (const m of this.hit) {
              if (m.userData.id !== f.id) continue;
              const geom = m.geometry,
                idx = geom.index.array,
                pos = geom.attributes.position;
              for (let i = 0; i < idx.length; i += 3) {
                const [a, b, c] = [0, 1, 2].map((j) =>
                  V().fromBufferAttribute(pos, idx[i + j]),
                );
                const area = new T.Triangle(a, b, c).getArea();
                if (area > best) {
                  best = area;
                  anchor
                    .copy(a)
                    .add(b)
                    .add(c)
                    .multiplyScalar(1 / 3)
                    .sub(this.center);
                }
              }
            }
            this.anchors.set(f.id, anchor);
          }
        }
        const [x, y] = project(anchor.clone());
        if (!at(x, y)) continue;
        // Never identify a rear face by putting its leader on an unrelated front face.
        const trace = new T.Raycaster(
          anchor.clone().addScaledVector(look, this.radius * 3),
          look.clone().negate(),
          0,
          this.radius * (3 - 1e-5),
        );
        if (trace.intersectObjects(this.hit, false).length) continue;
        if (f.kind !== "hole") mouths.push([x, y, 9]);
        visible.push({ f, x, y, active });
      }
      for (const { f, x, y, active } of visible) {
        if (labels.length >= 11) break;
        const sx = x > w / 2 ? 1 : -1,
          sy = y > h / 2 ? 1 : -1;
        const len = active ? 90 : 46;
        let tx,
          ty,
          ok = false;
        for (const [a, b] of [
          [sx, sy],
          [sx, -sy],
          [-sx, sy],
          [-sx, -sy],
          [sx, 0],
          [-sx, 0],
          [0, sy],
          [0, -sy],
        ]) {
          tx = x + a * (len / 2 + 23);
          ty = y + b * (active ? 41 : 32);
          if (
            tx < len / 2 + 6 ||
            tx > w - len / 2 - 6 ||
            ty < 59 ||
            ty > h - 64 ||
            (tx > w - len / 2 - 62 && Math.abs(ty - h / 2) < 108)
          )
            continue;
          if (
            mouths.some(
              ([px, py, r]) =>
                Math.abs(tx - px) < len / 2 + r * 0.58 &&
                Math.abs(ty - py) < 10 + r * 0.52,
            )
          )
            continue;
          if (
            occupied.some(
              ([cx, cy, r]) =>
                Math.abs(tx - cx) < (r + len) * 0.5 + 5 &&
                Math.abs(ty - cy) < 28,
            )
          )
            continue;
          ok = true;
          break;
        }
        if (!ok) continue;
        occupied.push([tx, ty, len]);
        const color = active ? "#006f69" : "#53687e";
        const dot = (this.original ? f.color : f.display_color) || "#adb9c8";
        paths.push(
          `<path d="M${x} ${y} L${tx} ${ty}" stroke="${color}" stroke-width="1.2" fill="none"/><circle cx="${x}" cy="${y}" r="3.2" fill="${color}" stroke="white" stroke-width="1.2"/>`,
        );
        labels.push(
          `<button class="pin ${active ? "active" : ""}" data-id="${f.id}" style="left:${tx}px;top:${ty}px"><i style="background:${dot}"></i>${f.id}${active ? " " + f.label : ""}</button>`,
        );
      }
    }
    if (w > 520) {
      const x = 52,
        y = h - 103;
      for (const [vec, c, l] of [
        [[1, 0, 0], "#c25255", "X"],
        [[0, 1, 0], "#188862", "Y"],
        [[0, 0, 1], "#2461d5", "Z"],
      ]) {
        const v = V(...vec).applyQuaternion(
          this.cam.quaternion.clone().invert(),
        );
        if (Math.hypot(v.x, v.y) < 0.1) continue;
        paths.push(
          `<line x1="${x}" y1="${y}" x2="${x + v.x * 28}" y2="${y - v.y * 28}" stroke="${c}" stroke-width="1.8"/><text x="${x + v.x * 38}" y="${y - v.y * 38 + 4}" fill="${c}" font-size="11" font-weight="bold" text-anchor="middle">${l}</text>`,
        );
      }
    }
    this.el("leaders").innerHTML = paths.join("");
    this.el("pins").innerHTML = labels.join("");
  }
}
