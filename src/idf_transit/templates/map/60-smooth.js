// ---------- smooth drawing: the cells as sample points, drawn by a WebGL shader at screen resolution ----------
// The two maps (isochrone, tabs) are coloured cell by cell (live.col, stat.col: 40-live.js); their colours go to a
// texture with one texel per 200 m cell (the fill lattice), and a custom layer draws it: each screen pixel finds its
// position on the lattice (LIVE.lattice: Web Mercator -> lattice, a polynomial fitted at build time, exact to < 1 mm)
// and takes, among the four nearest cell centres, the colour with the largest bilinear weight. Band edges, the isochrone's
// outline and categorical maps (lines, the city) all come out as smooth curves; hatched cells (a bus or tram after
// the last heavy line) get screen-space stripes. Unticking "Smooth drawing" shows the squares (the raster layers).
const smooth = { on: true, layers: {}, drawn: null };
// a lost WebGL context, until its layers are back (smoothRestore, ticket #64): the page keeps answering (a click, a
// setting), the colours are kept, MapLibre's style (none meanwhile) isn't called
let glLost = false;
const smoothOn = () => smooth.on && !!smooth.gl2;
const SMOOTH_VS = `#version 300 es
in vec2 a_world; in vec2 a_cc; uniform mat4 u_matrix; out vec2 v_cc;
void main() { v_cc = a_cc; gl_Position = u_matrix * vec4(a_world, 0.0, 1.0); }`;
// The lattice position of each screen pixel comes from a mesh: the polynomial is evaluated once per vertex (in JS,
// SMOOTH_MESH² quads over the layer) and interpolated in between, < 0.1 m off at 128 (it was per pixel: half the
// frame time on a slow tablet's GPU).
const SMOOTH_MESH = 128;
const SMOOTH_FS = `#version 300 es
precision highp float; precision highp int;
uniform highp sampler2D u_col; uniform highp sampler2D u_flag;
uniform ivec2 u_size; uniform float u_opacity; uniform float u_hatch; uniform bool u_flags; uniform bool u_blend;
// a finer lattice (u_scale texels per 200 m cell, its first texel u_origin) drawn only inside u_rect, its
// texels clamped to it; the 200 m layers leave u_hole to it (both in 200 m cell coordinates, centres at integers)
uniform float u_scale; uniform vec2 u_origin; uniform vec4 u_hole; uniform vec4 u_rect; uniform int u_clamp;
in vec2 v_cc; out vec4 o;
bool outside(ivec2 q) { return q.x < 0 || q.y < 0 || q.x >= u_size.x || q.y >= u_size.y; }
ivec2 inside(ivec2 q) { return clamp(q, ivec2(0), u_size - 1); }
vec4 colAt(ivec2 q) { if (u_clamp == 1) q = inside(q); return outside(q) ? vec4(0.0) : texelFetch(u_col, q, 0); }
float flagAt(ivec2 q) { if (u_clamp == 1) q = inside(q); return outside(q) ? 0.0 : texelFetch(u_flag, q, 0).r; }
vec4 shade(vec2 cc) {  // premultiplied colour at lattice point cc: the colour of most bilinear weight around it
  vec2 b = floor(cc), f = cc - b;
  ivec2 q = ivec2(b);
  vec4 c[4]; float g[4]; float w[4];
  c[0] = colAt(q); c[1] = colAt(q + ivec2(1, 0)); c[2] = colAt(q + ivec2(0, 1)); c[3] = colAt(q + ivec2(1, 1));
  g[0] = 0.0; g[1] = 0.0; g[2] = 0.0; g[3] = 0.0;  // no hatched cell in the layer: no flag lookups
  if (u_flags) { g[0] = flagAt(q); g[1] = flagAt(q + ivec2(1, 0)); g[2] = flagAt(q + ivec2(0, 1)); g[3] = flagAt(q + ivec2(1, 1)); }
  // the four the same (most pixels: inside a band, or outside the map): that colour, as the vote below gives
  if (c[0] == c[1] && c[0] == c[2] && c[0] == c[3] && g[0] == g[1] && g[0] == g[2] && g[0] == g[3]) {
    if (c[0].a <= 0.0) return vec4(0.0);
    vec3 rgb = c[0].rgb;
    if (g[0] > 0.5 && mod(gl_FragCoord.x - gl_FragCoord.y, u_hatch) < 0.45 * u_hatch) rgb = mix(rgb, vec3(1.0), 0.8);
    float alpha = c[0].a * u_opacity;
    return vec4(rgb * alpha, alpha);
  }
  w[0] = (1.0 - f.x) * (1.0 - f.y); w[1] = f.x * (1.0 - f.y); w[2] = (1.0 - f.x) * f.y; w[3] = f.x * f.y;
  if (u_blend) {  // the density: the four colours blended by distance, so the cells fade into each other (the user)
    vec4 m = vec4(0.0);
    for (int k = 0; k < 4; k++) m += w[k] * vec4(c[k].rgb * c[k].a, c[k].a);
    return m * u_opacity;
  }
  int best = 0; float bestW = -1.0;
  for (int a = 0; a < 4; a++) {
    float s = 0.0;
    for (int k = 0; k < 4; k++) if (c[k] == c[a] && g[k] == g[a]) s += w[k];
    if (s > bestW) { bestW = s; best = a; }
  }
  vec4 col = c[best];
  vec3 rgb = col.rgb;
  if (g[best] > 0.5 && mod(gl_FragCoord.x - gl_FragCoord.y, u_hatch) < 0.45 * u_hatch) rgb = mix(rgb, vec3(1.0), 0.8);
  float alpha = col.a * u_opacity;
  return vec4(rgb * alpha, alpha);
}
void main() {
  vec2 cc = v_cc;
  if (cc.x >= u_hole.x && cc.x < u_hole.z && cc.y >= u_hole.y && cc.y < u_hole.w) discard;
  if (u_clamp == 1 && !(cc.x >= u_rect.x && cc.x < u_rect.z && cc.y >= u_rect.y && cc.y < u_rect.w)) discard;
  cc = (cc + 0.5) * u_scale - 0.5 - u_origin;
  // zoomed out, a pixel spans several cells: average samples spread over its footprint (no speckles, no
  // shimmer when panning); zoomed in, one sample (the footprint is under half a cell)
  vec2 dx = dFdx(cc), dy = dFdy(cc);
  float span = max(length(dx), length(dy));
  vec4 acc = vec4(0.0);
  if (span < 0.5) acc = shade(cc);
  else {
    int n = span < 1.5 ? 2 : 4;
    for (int i = 0; i < 4; i++) for (int j = 0; j < 4; j++) {
      if (i >= n || j >= n) continue;
      vec2 off = (vec2(float(i), float(j)) + 0.5) / float(n) - 0.5;
      acc += shade(cc + off.x * dx + off.y * dy);
    }
    acc /= float(n * n);
  }
  if (acc.a <= 0.0) discard;
  o = acc;
}`;
// The mesh over the layer's rectangle (Mercator corners tl, br): per vertex its Mercator position and its lattice
// position (LIVE.lattice's polynomial, in 200 m cells), two triangles per quad.
// Drawn once, shown many times: the layer is drawn into a texture a little larger than the screen (SMOOTH_MARGIN
// of the view on each side), and each frame only shows that texture where it lies. It is drawn again when what it
// shows changes (colours, the finer tiles' hole), when the view leaves it or zooms more than SMOOTH_RESCALE away,
// and once the map stops at another zoom or offset (sharp again). On a slow tablet a pan went from 100-400 ms a
// frame (the shader over every screen pixel) to the cost of one texture.
const SMOOTH_MARGIN = 0.25, SMOOTH_RESCALE = 2 ** 0.3;
// the layer's texture at most at 2x the CSS pixels on phones (PHONE_LIGHT): the map and its labels at the screen's
// own resolution (3x), the colours (smooth areas) at 2x, interpolated; 3x textures stalled a headless phone
const smoothTexScale = () => PHONE_LIGHT ? Math.min(1, 2 / map.getPixelRatio()) : 1;
const BLIT_VS = `#version 300 es
in vec2 a_world; in vec2 a_uv; uniform mat4 u_matrix; out vec2 v_uv;
void main() { v_uv = a_uv; gl_Position = u_matrix * vec4(a_world, 0.0, 1.0); }`;
const BLIT_FS = `#version 300 es
precision mediump float;
uniform sampler2D u_tex; uniform float u_opacity; uniform bool u_grey; in vec2 v_uv; out vec4 o;
void main() {
  o = texture(u_tex, v_uv) * u_opacity;
  if (u_grey) o.rgb = vec3(dot(o.rgb, vec3(0.299, 0.587, 0.114)));  // an isochrone out of date (40-live.js liveStale)
}`;
// The view's rectangle in Web Mercator [x0, y0, x1, y1] (north up, no tilt: 20-map.js)
function viewRect() {
  const c = map.getCanvas(), a = map.unproject([0, 0]), b = map.unproject([c.clientWidth, c.clientHeight]);
  const p = maplibregl.MercatorCoordinate.fromLngLat(a), q = maplibregl.MercatorCoordinate.fromLngLat(b);
  return [p.x, p.y, q.x, q.y];
}
function smoothMesh(tl, br) {
  const L = LIVE.lattice, N = SMOOTH_MESH, vertices = new Float32Array((N + 1) * (N + 1) * 4);
  for (let j = 0, k = 0; j <= N; j++) for (let i = 0; i <= N; i++) {
    const x = tl.x + (br.x - tl.x) * i / N, y = tl.y + (br.y - tl.y) * j / N;
    const nx = (x - L.center[0]) / L.half[0], ny = (y - L.center[1]) / L.half[1];
    let u = 0, v = 0;
    L.terms.forEach(([a, b], t) => { const m = nx ** a * ny ** b; u += L.cu[t] * m; v += L.cv[t] * m; });
    vertices.set([x, y, u, v], 4 * k++);
  }
  const indices = new Uint16Array(N * N * 6);
  for (let j = 0, k = 0; j < N; j++) for (let i = 0; i < N; i++) {
    const a = j * (N + 1) + i, b = a + 1, c = a + N + 1, d = c + 1;
    indices.set([a, b, d, a, d, c], 6 * k++);
  }
  return { vertices, indices };
}
function smoothLayer(id, visible, opacity) {  // visible(): whether the layer it stands for shows
  const L = LIVE.lattice;
  const layer = { id, type: "custom", renderingMode: "2d", visible, opacity, ready: false,
    w: L.width, h: L.height, scale: 1, origin: [0, 0], hole: [1, 1, 0, 0], rect: [0, 0, 0, 0], clamp: 0,
    onAdd(m, gl) {
      const sh = (type, src) => { const x = gl.createShader(type); gl.shaderSource(x, src); gl.compileShader(x);
        if (!gl.getShaderParameter(x, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(x)); return x; };
      const prog = gl.createProgram();
      gl.attachShader(prog, sh(gl.VERTEX_SHADER, SMOOTH_VS)); gl.attachShader(prog, sh(gl.FRAGMENT_SHADER, SMOOTH_FS));
      gl.linkProgram(prog);
      if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(prog));
      const [tl, tr, br, bl] = LIVE.corners.map(c => maplibregl.MercatorCoordinate.fromLngLat(c));
      const { vertices, indices } = smoothMesh(tl, br);
      const prev = gl.getParameter(gl.VERTEX_ARRAY_BINDING);  // MapLibre's, put back after
      const vao = gl.createVertexArray(); gl.bindVertexArray(vao);  // its own: MapLibre's keep their element buffers
      this.buf = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, this.buf);
      gl.bufferData(gl.ARRAY_BUFFER, vertices, gl.STATIC_DRAW);
      this.ibuf = gl.createBuffer(); gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, this.ibuf);
      gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, indices, gl.STATIC_DRAW);
      this.nIndices = indices.length;
      const at = n => gl.getAttribLocation(prog, n);
      gl.enableVertexAttribArray(at("a_world")); gl.vertexAttribPointer(at("a_world"), 2, gl.FLOAT, false, 16, 0);
      gl.enableVertexAttribArray(at("a_cc")); gl.vertexAttribPointer(at("a_cc"), 2, gl.FLOAT, false, 16, 8);
      gl.bindVertexArray(prev);
      this.vao = vao;
      const tex = () => { const t = gl.createTexture(); gl.bindTexture(gl.TEXTURE_2D, t);
        for (const k of [gl.TEXTURE_MIN_FILTER, gl.TEXTURE_MAG_FILTER]) gl.texParameteri(gl.TEXTURE_2D, k, gl.NEAREST);
        for (const k of [gl.TEXTURE_WRAP_S, gl.TEXTURE_WRAP_T]) gl.texParameteri(gl.TEXTURE_2D, k, gl.CLAMP_TO_EDGE);
        return t; };
      // the texture it is drawn into, and the program showing it (a quad: Mercator corners, texture corners)
      const bs = gl.createProgram();
      gl.attachShader(bs, sh(gl.VERTEX_SHADER, BLIT_VS)); gl.attachShader(bs, sh(gl.FRAGMENT_SHADER, BLIT_FS));
      gl.linkProgram(bs);
      if (!gl.getProgramParameter(bs, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(bs));
      const prev2 = gl.getParameter(gl.VERTEX_ARRAY_BINDING), bvao = gl.createVertexArray(); gl.bindVertexArray(bvao);
      const bbuf = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, bbuf);
      gl.bufferData(gl.ARRAY_BUFFER, 16 * 4, gl.DYNAMIC_DRAW);
      const bat = n => gl.getAttribLocation(bs, n);
      gl.enableVertexAttribArray(bat("a_world")); gl.vertexAttribPointer(bat("a_world"), 2, gl.FLOAT, false, 16, 0);
      gl.enableVertexAttribArray(bat("a_uv")); gl.vertexAttribPointer(bat("a_uv"), 2, gl.FLOAT, false, 16, 8);
      gl.bindVertexArray(prev2);
      this.blit = { prog: bs, vao: bvao, buf: bbuf, tex: null, fb: gl.createFramebuffer(), w: 0, h: 0, key: null, rect: null, z: 0,
                    uni: { m: gl.getUniformLocation(bs, "u_matrix"), t: gl.getUniformLocation(bs, "u_tex"), o: gl.getUniformLocation(bs, "u_opacity"), g: gl.getUniformLocation(bs, "u_grey") } };
      Object.assign(this, { gl, prog, col: tex(), flag: tex(), version: (this.version || 0) + 1, stale: false,
        uni: Object.fromEntries(["u_matrix", "u_col", "u_flag", "u_flags", "u_blend", "u_size", "u_opacity", "u_hatch",
                                 "u_scale", "u_origin", "u_hole", "u_rect", "u_clamp"]
          .map(n => [n, gl.getUniformLocation(prog, n)])) });
    },
    upload(rgba, flags, w = L.width, h = L.height) {
      const gl = this.gl;
      this.w = w; this.h = h;
      this.rgba = rgba; this.flags = flags;  // kept: the finer layer falls back on the 200 m colours, and a lost
      this.anyFlag = flags.some(f => f);     // context gets them back (smoothRestore)
      this.ready = true;
      this.version++;
      // the context lost, or restored and the layer not added back yet: its textures are gone (binding one is an
      // error, and the colours went into whichever of MapLibre's textures was bound: the labels' glyphs, drawn as
      // black bars). Uploaded when the layer is added back
      if (this.stale) return;
      gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
      gl.bindTexture(gl.TEXTURE_2D, this.col);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, w, h, 0, gl.RGBA, gl.UNSIGNED_BYTE, rgba);
      gl.bindTexture(gl.TEXTURE_2D, this.flag);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.R8, w, h, 0, gl.RED, gl.UNSIGNED_BYTE, flags);
      map.triggerRepaint();
    },
    // before MapLibre's frame: the layer into its texture, when the one it has will not do (see SMOOTH_MARGIN)
    prerender(gl) {
      if (!this.ready || !smoothOn() || !this.visible()) return;
      const b = this.blit, c = map.getCanvas(), W = c.width, H = c.height, z = map.getZoom(), v = viewRect();
      const key = JSON.stringify([this.version, this.w, this.h, this.scale, this.origin, this.hole, this.rect, this.clamp,
                                  this.anyFlag, W, H, map.getPixelRatio()]);
      const r = b.rect, ratio = 2 ** Math.abs(z - b.z);
      const inside = r && v[0] >= r[0] && v[1] >= r[1] && v[2] <= r[2] && v[3] <= r[3];
      const exact = r && z === b.z && v.every((x, i) => x === b.view[i]);
      if (b.key === key && inside && ratio < SMOOTH_RESCALE && (exact || map.isMoving())) return;
      const mx = (v[2] - v[0]) * SMOOTH_MARGIN, my = (v[3] - v[1]) * SMOOTH_MARGIN;
      const rect = [v[0] - mx, v[1] - my, v[2] + mx, v[3] + my];
      const k = smoothTexScale();
      const tw = Math.min(Math.round(W * k * (1 + 2 * SMOOTH_MARGIN)), gl.getParameter(gl.MAX_TEXTURE_SIZE));
      const th = Math.min(Math.round(H * k * (1 + 2 * SMOOTH_MARGIN)), gl.getParameter(gl.MAX_TEXTURE_SIZE));
      if (!b.tex || b.w !== tw || b.h !== th) {
        if (b.tex) gl.deleteTexture(b.tex);
        b.tex = gl.createTexture(); gl.bindTexture(gl.TEXTURE_2D, b.tex);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, tw, th, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
        for (const k of [gl.TEXTURE_WRAP_S, gl.TEXTURE_WRAP_T]) gl.texParameteri(gl.TEXTURE_2D, k, gl.CLAMP_TO_EDGE);
        b.w = tw; b.h = th;
      }
      gl.bindFramebuffer(gl.FRAMEBUFFER, b.fb);
      gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, b.tex, 0);
      gl.viewport(0, 0, tw, th);
      for (const k of [gl.SCISSOR_TEST, gl.DEPTH_TEST, gl.STENCIL_TEST, gl.CULL_FACE]) gl.disable(k);
      gl.colorMask(true, true, true, true);
      gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT);
      // Mercator rect -> clip space, north at the top (texture row 0: south)
      const sx = 2 / (rect[2] - rect[0]), sy = -2 / (rect[3] - rect[1]);
      this.draw(gl, new Float32Array([sx, 0, 0, 0, 0, sy, 0, 0, 0, 0, 1, 0, -1 - rect[0] * sx, 1 - rect[1] * sy, 0, 1]), 1);
      gl.bindFramebuffer(gl.FRAMEBUFFER, null);
      gl.bindBuffer(gl.ARRAY_BUFFER, b.buf);
      gl.bufferSubData(gl.ARRAY_BUFFER, 0, new Float32Array([rect[0], rect[1], 0, 1, rect[2], rect[1], 1, 1,
                                                             rect[0], rect[3], 0, 0, rect[2], rect[3], 1, 0]));
      Object.assign(b, { key, rect, z, view: v });
    },
    render(gl, args) {
      const b = this.blit;
      if (!this.ready || !smoothOn() || !this.visible() || !b.rect) return;
      const matrix = args?.defaultProjectionData?.mainMatrix || args?.modelViewProjectionMatrix || args;
      const prev = gl.getParameter(gl.VERTEX_ARRAY_BINDING);
      gl.useProgram(b.prog);
      gl.bindVertexArray(b.vao);
      gl.uniformMatrix4fv(b.uni.m, false, matrix);
      gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, b.tex); gl.uniform1i(b.uni.t, 0);
      // its own zoom: pixel for pixel; zoomed since (during a pinch): interpolated
      const f = map.getZoom() === b.z && smoothTexScale() === 1 ? gl.NEAREST : gl.LINEAR;
      for (const k of [gl.TEXTURE_MIN_FILTER, gl.TEXTURE_MAG_FILTER]) gl.texParameteri(gl.TEXTURE_2D, k, f);
      gl.uniform1f(b.uni.o, this.opacity * zoomFade(map.getZoom()));
      gl.uniform1i(b.uni.g, live.stale && id.startsWith("live-") ? 1 : 0);
      gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
      gl.bindVertexArray(prev);
    },
    draw(gl, matrix, opacity) {  // the layer itself (the lattice shader over the mesh), with this matrix
      gl.useProgram(this.prog);
      const prev = gl.getParameter(gl.VERTEX_ARRAY_BINDING);
      gl.bindVertexArray(this.vao);
      gl.uniformMatrix4fv(this.uni.u_matrix, false, matrix);
      gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, this.col); gl.uniform1i(this.uni.u_col, 0);
      gl.activeTexture(gl.TEXTURE1); gl.bindTexture(gl.TEXTURE_2D, this.flag); gl.uniform1i(this.uni.u_flag, 1);
      gl.uniform1i(this.uni.u_flags, this.anyFlag ? 1 : 0);
      gl.uniform1i(this.uni.u_blend, id === "density-smooth" ? 1 : 0);
      gl.uniform2i(this.uni.u_size, this.w, this.h);
      gl.uniform1f(this.uni.u_scale, this.scale);
      gl.uniform2f(this.uni.u_origin, ...this.origin);
      gl.uniform4f(this.uni.u_hole, ...this.hole);
      gl.uniform4f(this.uni.u_rect, ...this.rect);
      gl.uniform1i(this.uni.u_clamp, this.clamp);
      gl.uniform1f(this.uni.u_opacity, opacity);
      gl.uniform1f(this.uni.u_hatch, HATCH_PX * map.getPixelRatio() * smoothTexScale());  // its texture's pixels
      gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
      gl.drawElements(gl.TRIANGLES, this.nIndices, gl.UNSIGNED_SHORT, 0);
      gl.bindVertexArray(prev);
      gl.activeTexture(gl.TEXTURE0);
    } };
  return layer;
}
// Zoomed in, the colours fade so the streets and their names under them stay readable: full opacity up to
// zoom 12, 60% of it from zoom 15 (the square layers: zoomOpacity, the same curve as a MapLibre expression).
const zoomFade = z => z <= 12 ? 1 : z >= 15 ? 0.6 : 1 - 0.4 * (z - 12) / 3;
const zoomOpacity = op => ["interpolate", ["linear"], ["zoom"], 12, op, 15, op * 0.6];
function initSmooth() {
  smooth.gl2 = typeof WebGL2RenderingContext !== "undefined" && map.painter?.context?.gl instanceof WebGL2RenderingContext
    || (() => { try { return !!document.createElement("canvas").getContext("webgl2"); } catch { return false; } })();
  if (!smooth.gl2 || !LIVE.lattice) { document.getElementById("smooth-row").style.display = "none"; return; }
  const shown = id => () => map.getLayoutProperty(id, "visibility") !== "none";
  // the density map (polygons, one per cell) below the isochrone, as the polygons are
  for (const [id, key, vis, op, before] of [["density-smooth", "density", () => shown("grid-pop")() || shown("grid-jobs")(), 0.82, "grid-hit"],
                                            ["live-smooth", "live-tt", shown("live-tt"), 0.85, "communes"],
                                            ["stat-smooth", "stat", shown("stat"), 0.88, "communes"],
                                            ["live-fine", "fine", () => shown("live-tt")() && !!live.fine?.shown, 0.85, "communes"]]) {
    try { smooth.layers[key] = Object.assign(smoothLayer(id, vis, op), { before }); map.addLayer(smooth.layers[key], before); }
    catch (err) { console.warn("smooth drawing unavailable:", err); smooth.gl2 = false; }
  }
  map.on("moveend", () => map.triggerRepaint());  // the layers' textures drawn again for the view where it stopped
  document.getElementById("smooth").addEventListener("change", e => { smooth.on = e.target.checked; smoothSync(); fineSync(); });
  smoothDensity(document.querySelector('input[name="density"]:checked')?.value);
  smoothSync();
}
function staleSquares() {  // the isochrone's squares, when it is they that show: greyed as the smooth layers are
  if (!glLost) map.setPaintProperty("live-tt", "raster-saturation", live.stale && !smoothOn() ? -1 : 0);
}
function smoothSync() {  // the square layers show only when the smooth ones cannot
  if (glLost) return;  // a lost context: at the restore (smoothRestore)
  staleSquares();
  if (!smoothOn() && document.querySelector('input[name="density"]:checked')?.value !== "none") gridEnsure();
  for (const [key, lay] of Object.entries(smooth.layers)) {
    if (key === "fine") continue;
    const hide = smoothOn() && lay.ready;
    if (key === "density") for (const id of ["grid-pop", "grid-jobs"]) map.setPaintProperty(id, "fill-opacity", hide ? 0 : zoomOpacity(lay.opacity));
    else {
      map.setPaintProperty(key, "raster-opacity", hide ? 0 : zoomOpacity(lay.opacity));
      if (!hide && rasterStale.has(key)) rasterUpload(key, true);  // the squares show: their canvas now
    }
  }
  if (live.hatch) drawHatch();
  map.triggerRepaint();
}
// The density map's colours per cell (residents or jobs per km², the polygons' ramp) to its lattice texture.
async function smoothDensity(k) {
  const lay = smooth.layers.density;
  if (!lay || !lay.gl || (k !== "pop" && k !== "jobs")) return;
  try { await loadFill(); } catch (err) { return; }
  const g = DATA.grid, r = RAMPS[k], km2 = (g.size / 1000) ** 2, v = k === "pop" ? g.pop : g.jobs;
  const rgb = r.colors.map(h => [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16)));
  const byCell = new Uint32Array(LIVE.n_cells);
  for (let f = 0; f < g.cell.length; f++) {
    if (!(v[f] > 0)) continue;
    const d = v[f] / km2;
    let b = 0;
    while (b < r.breaks.length && d >= r.breaks[b]) b++;  // MapLibre "step": the first colour below the first break
    const [R, G, B] = rgb[b];
    byCell[g.cell[f]] = ((255 << 24) | (B << 16) | (G << 8) | R) >>> 0;
  }
  const lat = fill.lattice, N = lat.length, rgba = new Uint32Array(N);
  for (let q = 0; q < N; q++) { const c = lat[q]; if (c >= 0) rgba[q] = byCell[c]; }
  lay.upload(new Uint8Array(rgba.buffer), new Uint8Array(N));
  smoothSync();
}
// A map's colours (col: per cell) to its layer's lattice texture; flag: the hatch (per cell). Only the cells the
// squares draw (a pixel of the canvas index: smooth.drawn) are drawn.
async function smoothUpload(raster, col, flag = null) {
  const lay = smooth.layers[raster];
  if (!lay || !lay.gl) return;
  try { await loadFill(); } catch (err) { return; }
  const n = LIVE.n_cells, idx = live.idx;
  if (!smooth.drawn) {
    const d = smooth.drawn = new Uint8Array(n);
    for (let p = 0; p < idx.length; p++) { const k = idx[p]; if (k < n) d[k] = 1; }
  }
  const drawn = smooth.drawn, lat = fill.lattice, N = lat.length;
  const rgba = new Uint32Array(N), flags = new Uint8Array(N);
  for (let q = 0; q < N; q++) {
    const k = lat[q];
    if (k < 0 || !drawn[k]) continue;
    rgba[q] = col[k];
    if (flag && flag[k]) flags[q] = 255;
  }
  lay.upload(new Uint8Array(rgba.buffer), flags);
  smoothSync();
}
// ---------- a lost WebGL context (ticket #64) ----------
// A phone's browser may drop the page's GPU context (memory pressure, the tab in the background) and give it back
// later. MapLibre then rebuilds its style from a copy, its own layers and sources with it (the squares' canvases
// too), but not the custom layers: the smoothed maps vanished, and their next upload went into one of MapLibre's
// textures (black bars for names). Once the style is back, the layers are added back where they were (new programs,
// buffers and textures, onAdd) and given their last colours. A context not back within GL_LOST_WAIT ms: a message
// and a reload that keeps the view, the settings and the click (i18nSave, as for a change of language).
const GL_LOST_WAIT = 5000;
let glLostTimer = null;
function glRestored() {
  clearTimeout(glLostTimer); glLostTimer = null;
  document.getElementById("gl-lost")?.remove();
  // MapLibre sets its style again (setStyle) just before this event: the layers once it is loaded
  if (map.style?._loaded) smoothRestore(); else map.once("style.load", smoothRestore);
}
function smoothRestore() {
  glLost = false;
  staleSquares();
  const at = live.asked || live.origin;  // the marker where the last click was, made during the loss maybe
  if (at && map.getSource("live-origin"))
    map.getSource("live-origin").setData({ type: "Feature", geometry: { type: "Point", coordinates: [at.lng, at.lat] } });
  if (!Object.keys(smooth.layers).length) return;  // (no smooth drawing: nothing of ours to restore)
  for (const lay of Object.values(smooth.layers)) {
    if (map.getLayer(lay.id)) continue;
    try { map.addLayer(lay, map.getLayer(lay.before) ? lay.before : undefined); }
    catch (err) { console.warn("smooth drawing not restored:", err); continue; }
    if (lay.rgba) lay.upload(lay.rgba, lay.flags, lay.w, lay.h);
  }
  smoothSync();
  if (typeof fineSync === "function") fineSync();
}
map.on("webglcontextrestored", glRestored);
map.on("webglcontextlost", () => {
  glLost = true;
  for (const lay of Object.values(smooth.layers)) lay.stale = true;
  clearTimeout(glLostTimer);
  glLostTimer = setTimeout(() => {
    if (document.getElementById("gl-lost")) return;
    const d = document.createElement("div");
    d.id = "gl-lost"; d.className = "no-webgl"; Object.assign(d.style, { zIndex: 5, gap: "8px" });
    d.innerHTML = `<b>${tr("The browser has freed the map's graphics memory.")}</b>` +
      `<span>${tr("Reload the map to draw it again: the view, the settings and the isochrone are kept.")}</span>` +
      `<button type="button" style="align-self: flex-start; font: inherit; padding: 4px 12px">${tr("Reload the map")}</button>`;
    d.querySelector("button").addEventListener("click", () => { i18nSave(); location.reload(); });
    document.getElementById("map").appendChild(d);
  }, GL_LOST_WAIT);
});
