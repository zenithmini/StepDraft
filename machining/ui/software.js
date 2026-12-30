// Orthographic fallback for desktops without WebGL. Per-pixel depth is necessary
// at pocket walls and coaxial bores where sorting entire triangles is ambiguous.
import { Vector3 } from "./vendor.js";

export class SoftwareRenderer {
  constructor() {
    this.domElement = document.createElement("canvas");
    this.ctx = this.domElement.getContext("2d");
  }
  clear() {
    this.ctx.clearRect(0, 0, this.domElement.width, this.domElement.height);
    this.depth = this.face = this.frame = null;
  }
  setSize(width, height) {
    const canvas = this.domElement;
    // Supersample small screens while bounding memory on high-resolution displays.
    const scale = Math.min(2, Math.sqrt(1_600_000 / (width * height)));
    canvas.width = Math.max(1, Math.round(width * scale));
    canvas.height = Math.max(1, Math.round(height * scale));
    canvas.style.width = width + "px";
    canvas.style.height = height + "px";
    const n = canvas.width * canvas.height;
    this.frame = this.ctx.createImageData(canvas.width, canvas.height);
    this.depth = new Float32Array(n);
    this.face = new Int32Array(n);
  }
  render(world, camera) {
    if (!this.frame) return;
    const { width, height } = this.domElement;
    const pixels = this.frame.data;
    this.depth.fill(Infinity);
    this.face.fill(0);
    pixels.fill(0);
    world.updateMatrixWorld();
    camera.updateMatrixWorld();
    const zScale = (width * camera.zoom) / (camera.right - camera.left);
    const point = new Vector3();
    const ids = new Map();
    world.traverseVisible((mesh) => {
      if (!mesh.isMesh) return;
      const id = mesh.userData.id;
      if (!ids.has(id)) ids.set(id, ids.size + 1);
      const key = ids.get(id);
      const { geometry, material } = mesh;
      const color = material.color
        .clone()
        .add(material.emissive)
        .convertLinearToSRGB();
      const { position } = geometry.attributes;
      const vertices = new Float64Array(position.count * 3);
      for (let i = 0; i < position.count; i++) {
        point
          .fromBufferAttribute(position, i)
          .applyMatrix4(mesh.matrixWorld)
          .applyMatrix4(camera.matrixWorldInverse);
        const depth = -point.z * zScale;
        point.applyMatrix4(camera.projectionMatrix);
        vertices[i * 3] = ((1 + point.x) * width) / 2 - 0.5;
        vertices[i * 3 + 1] = ((1 - point.y) * height) / 2 - 0.5;
        vertices[i * 3 + 2] = depth;
      }
      const indices = geometry.index.array;
      for (let i = 0; i < indices.length; i += 3) {
        this.triangle(
          vertices,
          indices[i] * 3,
          indices[i + 1] * 3,
          indices[i + 2] * 3,
          color,
          key,
        );
      }
    });
    // Trace only visible boundaries. Split faces of the same bore share an ID.
    for (let i = 0; i < this.face.length; i++) {
      const id = this.face[i];
      if (!id) continue;
      if (
        (i % width && this.face[i - 1] !== id) ||
        (i >= width && this.face[i - width] !== id) ||
        (i % width < width - 1 && this.face[i + 1] !== id) ||
        (i + width < this.face.length && this.face[i + width] !== id)
      ) {
        pixels[i * 4] = 36;
        pixels[i * 4 + 1] = 60;
        pixels[i * 4 + 2] = 80;
      }
    }
    this.ctx.putImageData(this.frame, 0, 0);
  }

  triangle(p, a, b, c, color, key) {
    // Walk spans between the longest edge and each of the other two edges.
    if (p[a + 1] > p[b + 1]) [a, b] = [b, a];
    if (p[b + 1] > p[c + 1]) [b, c] = [c, b];
    if (p[a + 1] > p[b + 1]) [a, b] = [b, a];
    const { width, height } = this.domElement;
    const x = p[a],
      y = p[a + 1],
      z = p[a + 2];
    const dx = p[b] - x,
      dy = p[b + 1] - y,
      dz = p[b + 2] - z;
    const ex = p[c] - x,
      ey = p[c + 1] - y,
      ez = p[c + 2] - z;
    const det = dx * ey - dy * ex;
    if (Math.abs(det) < 1e-8) return;
    const zx = (dz * ey - dy * ez) / det,
      zy = (dx * ez - dz * ex) / det;
    const light = Math.max(
      0.54,
      Math.min(
        1.05,
        0.73 + (0.28 - 0.12 * zx - 0.22 * zy) / Math.hypot(zx, zy, 1),
      ),
    );
    const r = 255 * light * color.r,
      g = 255 * light * color.g,
      bv = 255 * light * color.b;
    const pixels = this.frame.data;
    const bottom = Math.min(height, Math.ceil(p[c + 1]));
    for (let row = Math.max(0, Math.ceil(y)); row < bottom; row++) {
      const u = x + ((row - y) * ex) / ey;
      const v =
        row < p[b + 1]
          ? x + ((row - y) * dx) / dy
          : p[b] + ((row - p[b + 1]) * (ex - dx)) / (ey - dy);
      const left = Math.max(0, Math.ceil(Math.min(u, v) - 1e-7));
      const right = Math.min(width - 1, Math.floor(Math.max(u, v) + 1e-7));
      let distance = z + (row - y) * zy + (left - x) * zx;
      for (let col = left; col <= right; col++, distance += zx) {
        const i = row * width + col;
        if (distance >= this.depth[i]) continue;
        this.depth[i] = distance;
        this.face[i] = key;
        pixels[i * 4] = r;
        pixels[i * 4 + 1] = g;
        pixels[i * 4 + 2] = bv;
        pixels[i * 4 + 3] = 255;
      }
    }
  }
}
