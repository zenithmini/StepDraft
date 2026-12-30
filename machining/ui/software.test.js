import test from "node:test";
import assert from "node:assert/strict";
import { SoftwareRenderer } from "./software.js";

function raster() {
  return Object.assign(Object.create(SoftwareRenderer.prototype), {
    domElement: { width: 10, height: 10 },
    depth: new Float32Array(100).fill(Infinity),
    face: new Int32Array(100),
    frame: { data: new Uint8ClampedArray(400) },
  });
}
const color = { r: 1, g: 0, b: 0 };

test("a sloped face occludes only the part of the bore behind it", () => {
  const wall = [0, 0, 1, 10, 0, 11, 0, 10, 1];
  const base = [0, 0, 5, 10, 0, 5, 0, 10, 5];
  for (const order of [
    [0, 1],
    [1, 0],
  ]) {
    const canvas = raster();
    for (const idx of order)
      canvas.triangle([wall, base][idx], 6, 3, 0, color, idx + 1);
    assert.equal(canvas.face[21], 1);
    assert.equal(canvas.face[26], 2);
    assert.equal(canvas.face[99], 0);
    assert.equal(canvas.depth[21], 2);
    assert.equal(canvas.depth[26], 5);
  }
});

test("zoomed faces are clipped to the viewport without cracks along the seam", () => {
  const canvas = raster();
  canvas.triangle(
    [-100, -100, 7, 100, -100, 7, 100, 100, 7],
    0,
    3,
    6,
    color,
    1,
  );
  canvas.triangle(
    [-100, -100, 7, -100, 100, 7, 100, 100, 7],
    0,
    3,
    6,
    color,
    1,
  );
  canvas.triangle([0, 0, 1, 1, 1, 1, 2, 2, 1], 0, 3, 6, color, 2);
  assert.ok(canvas.face.every((key) => key === 1));
  assert.ok(canvas.depth.every((z) => z === 7));
});
