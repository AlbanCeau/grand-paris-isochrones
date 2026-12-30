// idf_raptor in WebAssembly (rust/idf_raptor/src/wasm.rs): networks, timetables,
// isochrones and hover routes. Runs in the page's Web Worker (worker.js) and in
// Node (scripts/web_identity.mjs). `read(name)` gives a network file's bytes
// (an ArrayBuffer, decoded: `unbrotli`): fetch in the browser, fs in Node. Streets
// come in blocks around each click (`streets`), one file per block (`readBlock(b)`,
// its raw compressed bytes).

const DTYPE = { u8: [0, Uint8Array], i32: [1, Int32Array], i64: [2, BigInt64Array], f64: [3, Float64Array],
                u16: [4, Uint16Array] };
const PREFETCH_M = 2500;  // blocks within this distance of a click are fetched at once (the walk is 30 min)
const enc = new TextEncoder(), dec = new TextDecoder();
const arrayBytes = f => f.len * DTYPE[f.dtype][1].BYTES_PER_ELEMENT;  // a manifest array's decoded size

// A master network's street blocks: which are near a point, fetching them (which are loaded: the engine's
// store, Engine.isLoaded). index: the blocks' cumulative sizes (Uint32Array, streets.index.bin.brotli: a block
// with none has no file); readBlock(b): block b's file (raw bytes); decode(ArrayBuffer) -> ArrayBuffer;
// cache: a Map of decoded blocks (the engine reads each block once for all the master's networks, so a cache
// only helps a caller that frees and rebuilds networks).
export function streetBlocks(manifest, index, readBlock, decode, cache = new Map()) {
  const g = manifest.net.grid, pending = new Map();  // block -> promise of its bytes (in flight)
  return {
    near(lat, lon, metres) {  // blocks whose box comes within `metres` of the point
      const fl = Math.trunc(lat * 1e7), fo = Math.trunc(lon * 1e7);
      const rl = metres / 111111.111 * 1e7, ro = rl / Math.cos(lat * Math.PI / 180);
      const out = [];
      for (let r = Math.max(0, Math.floor((fl - rl - g.lat0) / g.dlat)); r <= Math.min(g.nrow - 1, Math.floor((fl + rl - g.lat0) / g.dlat)); r++)
        for (let c = Math.max(0, Math.floor((fo - ro - g.lon0) / g.dlon)); c <= Math.min(g.ncol - 1, Math.floor((fo + ro - g.lon0) / g.dlon)); c++) {
          const y0 = g.lat0 + r * g.dlat, x0 = g.lon0 + c * g.dlon;  // nearest point of the block to the click
          const dy = (Math.max(y0, Math.min(fl, y0 + g.dlat)) - fl) / rl, dx = (Math.max(x0, Math.min(fo, x0 + g.dlon)) - fo) / ro;
          if (dx * dx + dy * dy <= 1) out.push(r * g.ncol + c);
        }
      return out;
    },
    async fetch(ids) {  // [[block, decoded bytes]], every block's file fetched at once
      const out = [], waits = [];
      ids = [...ids].sort((a, b) => a - b).filter(b => {
        if (cache.has(b)) { out.push([b, cache.get(b)]); return false; }
        if (pending.has(b)) { waits.push(pending.get(b).then(bytes => out.push([b, bytes]))); return false; }  // fetched by another call
        return true;
      });
      const mine = new Map();  // this call's blocks: others wait for them
      for (const b of ids) {
        let ok, fail;
        const p = new Promise((r, j) => { ok = r; fail = j; });
        p.catch(() => {});  // nobody else waiting: not an unhandled rejection
        mine.set(b, { ok, fail }); pending.set(b, p);
      }
      await Promise.all(ids.map(async b => {
        const bytes = index[b + 1] > index[b] ? await decode(await readBlock(b)) : new ArrayBuffer(0);
        cache.set(b, bytes);
        pending.delete(b);
        mine.get(b).ok(bytes);
        out.push([b, bytes]);
      })).catch(e => {  // the calls waiting for this call's blocks fail too (they waited forever)
        for (const b of ids) if (pending.has(b)) { pending.delete(b); mine.get(b).fail(e); }
        throw e;
      });
      await Promise.all(waits);
      return out;
    },
  };
}

// The points reached sooner on foot (Engine.onFoot, walks) put into a click's minutes, line tags (0: on foot) and minutes by
// rank.
export function sooner(walked, m, tags = null, ranks = []) {
  for (let i = 0; i < walked.length; i += 2) {
    const p = walked[i], t = Math.floor(walked[i + 1] / 60);
    m[p] = t;
    if (tags) tags[p] = 0;
    for (const r of ranks) if (r[p] > t) r[p] = t;
  }
}

// The same for the finer map's bytes (Engine.fineMinutes) of `n` points: the timed rider's have 9 rows, the ranks from the third.
export function fineSooner(walked, m, n) {
  const row = i => m.subarray(i * n, (i + 1) * n);
  sooner(walked, row(0), null, m.length === 9 * n ? [2, 3, 4, 5, 6, 7, 8].map(row) : []);
}

export class Engine {
  static async create(wasm) {  // its bytes, or the module already compiled
    const module = wasm instanceof WebAssembly.Module ? wasm : await WebAssembly.compile(wasm);
    const instance = await WebAssembly.instantiate(module, { env: { now_ms: () => performance.now() } });
    return new Engine(instance.exports);
  }
  constructor(x) { this.x = x; }
  _bytes(ptr, len) { return new Uint8Array(this.x.memory.buffer, ptr >>> 0, len >>> 0); }  // wasm32 pointers are unsigned
  _error(what) {
    const msg = dec.decode(this._bytes(this.x.error_ptr(), this.x.error_len()).slice());
    return new Error(`${what}: ${msg}`);
  }
  // a brotli stream (the site's .brotli files) -> ArrayBuffer (wasm.rs unbrotli); `size`: the decoded size when
  // known (the manifest's arrays), reserved once instead of grown (the engine's memory keeps its peak)
  unbrotli(bytes, size = 0) {
    const b = new Uint8Array(bytes), p = this.x.alloc(b.length);
    this._bytes(p, b.length).set(b);
    if (!this.x.unbrotli_sized(p, b.length, size)) throw this._error("decoding");
    const out = this._bytes(this.x.out_ptr(), this.x.out_len()).slice().buffer;
    this.x.out_free();
    return out;
  }
  stageBrotli(name, dtype, bytes, size = 0) {  // the same from its .brotli file, decoded in wasm memory (wasm.rs stage_brotli)
    const b = new Uint8Array(bytes), n = enc.encode(name);
    const p = this.x.alloc(b.length), q = this.x.alloc(n.length);
    this._bytes(p, b.length).set(b);
    this._bytes(q, n.length).set(n);
    const ok = this.x.stage_brotli(q, n.length, p, b.length, DTYPE[dtype][0], size);
    this.x.dealloc(q, n.length);
    if (!ok) throw this._error("decoding");
  }
  // one file into the staging area: `read` gives it decoded, or (read.raw) as its .brotli bytes
  _stageFile(read, name, f, bytes) {
    if (read.raw) this.stageBrotli(name, f.dtype, bytes, arrayBytes(f)); else this.stage(name, f.dtype, bytes);
  }
  stage(name, dtype, bytes) {  // hand one array over (copied into wasm memory)
    const b = new Uint8Array(bytes), n = enc.encode(name);
    const p = this.x.alloc(b.length), q = this.x.alloc(n.length);
    this._bytes(p, b.length).set(b);
    this._bytes(q, n.length).set(n);
    this.x.stage(q, n.length, p, b.length, DTYPE[dtype][0]);
    this.x.dealloc(q, n.length);
  }
  _has(fn, key) {  // whether the engine holds a master's shared arrays under `key` (wasm.rs net_has_egress, transit_has_core)
    const n = enc.encode(key), q = this.x.alloc(n.length);
    this._bytes(q, n.length).set(n);
    const r = this.x[fn](q, n.length);
    this.x.dealloc(q, n.length);
    return !!r;
  }
  // A master's files for one network, `shared` ones skipped while another network of the master holds them in the
  // engine (`held()`): fetched all at once (a round trip each would add up on a slow line). Returns [names, bytes].
  // The caller stages and builds with no await after this: the staging area is shared, and a network freed in
  // between could take the shared arrays with it (checked again once the others are here, before the build).
  async _fetchFor(files, names, read, shared, held) {
    const got = new Map(), fetch = async ks => {
      const b = await Promise.all(ks.map(k => read(files[k].path, arrayBytes(files[k]))));
      ks.forEach((k, i) => got.set(k, b[i]));
    };
    await fetch(names.filter(k => !(shared(k) && held())));
    if (!held()) await fetch(names.filter(k => !got.has(k)));  // freed meanwhile, or never held: the whole set
    return [...got];
  }
  // A network (manifest from net/<id>/manifest.json): stops' street vertices, the
  // pruned egress table, entrances; no streets yet (`streets` adds blocks). `read(path, size)`: a file's bytes,
  // decoded; with `read.raw` set, its .brotli bytes as fetched (decoded here, straight into wasm memory).
  // The master's egress table is decoded once for all its networks (wasm.rs member_egress): each other network of
  // the master stages its bits only (egress.member).
  async network(manifest, read, onBuilt = () => {}) {
    const names = Object.keys(manifest.files).filter(k => k !== "pattern_mode");
    const ekey = `${manifest.files["egress.stops"]?.path}|${manifest.net.secs_step ?? 1}`;
    const files = await this._fetchFor(manifest.files, names, read, k => k.startsWith("egress.") && k !== "egress.member",
                                       () => this._has("net_has_egress", ekey));
    const t0 = performance.now();
    // then staged and built with no await in between: the staging area is shared, another build can't interleave
    for (const f of files) { this._stageFile(read, f[0], manifest.files[f[0]], f[1]); f[1] = null; }
    this._strings("net.egress", [ekey]);
    // the master's street pairs, loaded once for all its networks (wasm.rs, query.rs StreetStore)
    this._strings("net.streets", [manifest.net.blocks]);
    const g = manifest.net.grid;
    this.stage("net.params", "i32", new Int32Array([manifest.net.n_vertices, manifest.net.n_pairs, manifest.net.n_points,
      g.lat0, g.lon0, g.dlat, g.dlon, g.nrow, g.ncol, manifest.member ?? 0, manifest.net.secs_step ?? 1]).buffer);
    const s = manifest.settings, f32mm = v => Math.trunc(Math.fround(Math.fround(v) * Math.fround(1000)));
    const h = this.x.net_build(Math.fround(s.walk_speed_mode), f32mm(s.walk_speed_mode), f32mm(s.walk_speed),
      s.max_walk_min, s.max_trip_min, s.max_rides, s.window_min, s.percentiles[0],
      s.board_wait_sec ?? 60);  // ticket #52: the export writes the model's wait
    if (!h) throw this._error("network");
    this.percentile = s.percentiles[0];  // setTimed's other value (the same for every network)
    onBuilt(performance.now() - t0);  // the build alone, without the download
    return h;
  }
  // Loads the blocks near a point (the pointer resting over the map: by the click, its streets are here).
  async prefetch(net, lat, lon, blocks) {
    const ids = blocks.near(lat, lon, PREFETCH_M).filter(b => !this.isLoaded(net, b));
    if (ids.length) for (const [b, bytes] of await blocks.fetch(ids)) {
      if (!this.isLoaded(net, b)) this.addBlock(net, b, bytes);
    }
  }
  // whether a street block is in the network's store (read for it or another network of its master: wasm.rs)
  isLoaded(net, block) { return !!this.x.net_block_loaded(net, block); }
  streetPairs(net) { return this.x.net_street_pairs(net); }  // the store's size (pairs loaded)
  // empties the network's street store, shared by its master's networks (wasm.rs net_streets_reset): garbage
  // collection, the clicks that follow read their blocks again
  resetStreets(net) { if (!this.x.net_streets_reset(net)) throw this._error("streets"); }
  // A decoded block file (empty: no streets there). `forWalks`: what a walk takes only, less memory (wasm.rs net_add_block).
  addBlock(net, block, bytes, forWalks = false) {
    const b = new Uint8Array(bytes), p = this.x.alloc(b.length);
    this._bytes(p, b.length).set(b);
    if (!this.x.net_add_block(net, block, p, b.length, forWalks ? 1 : 0)) throw this._error(`street block ${block}`);
  }
  need(net, lat, lon) {  // street blocks a click still needs
    const n = this.x.net_need(net, lat, lon);
    if (n < 0) throw this._error("streets");
    return Array.from(new Uint32Array(this._bytes(this.x.out_ptr(), 4 * n).slice().buffer));
  }
  // Asks the engine something that may need more streets (wasm.rs or_blocks): `ask` gives a count, or -1 (an error), or
  // less, minus the blocks to load less one. { out } (the engine's output, a Uint8Array copied) or { need } (the blocks).
  _ask(what, ask) {
    const n = ask();
    if (n === -1) throw this._error(what);
    const out = this._bytes(this.x.out_ptr(), this.x.out_len()).slice();
    return n >= 0 ? { out } : { need: Array.from(new Uint32Array(out.buffer)) };
  }
  // The same until it has its streets. `ask` runs more than once, with other queries in between: it sets what it relies on.
  // `turn`: runs what uses the engine (worker.js), not the wait for the files. `forWalks`: the streets are walked along only
  // (addBlock), as those of a trip on foot all the way.
  async _loading(net, blocks, what, ask, { turn = f => f(), forWalks = true } = {}) {
    for (let round = 0, files = []; round < 200; round++) {
      const got = await turn(() => {
        for (const [b, bytes] of files) if (!this.isLoaded(net, b)) this.addBlock(net, b, bytes, forWalks);
        return this._ask(what, ask);
      });
      if (got.out) return got.out;
      files = await blocks.fetch(got.need);
    }
    throw new Error(`${what}: blocks keep missing`);
  }
  // Where the grid's points are, for the walks all the way: their columns then their rows on the 200 m lattice (Uint16Array,
  // data/places.bin.brotli) from its lower-left corner `origin` (manifest.net.lattice_origin).
  setPlaces(p, origin) {
    this.stage("places.ix", "u16", this._view(p.subarray(0, p.length / 2)));
    this.stage("places.iy", "u16", this._view(p.subarray(p.length / 2)));
    if (!this.x.set_places(origin[0], origin[1])) throw this._error("places");
  }
  // Points on no lattice, by their latitudes and longitudes (Float64Array): parity_web.py's.
  setPlacesAt(lat, lon) {
    this.stage("places.lat", "f64", this._view(lat));
    this.stage("places.lon", "f64", this._view(lon));
    if (!this.x.set_places(0, 0)) throw this._error("places");
  }
  // The last step of a click's minutes `m` (Uint8Array, 255: not reached; ticket #88, on_foot.rs): the points reached sooner
  // on foot all the way, whose walk has no limit but the trip's, as [point, seconds, point, seconds, ...]. `sooner` puts
  // them in. The click's streets (`streets`) first. null: more streets are needed (`walks` loads them), or may be.
  onFoot(net, lat, lon, m) {
    const { out } = this._ask("walks", this._foot(net, lat, lon, m, 1));
    return out ? new Int32Array(out.buffer) : null;
  }
  async walks(net, lat, lon, m, blocks, turn) {
    return new Int32Array((await this._loading(net, blocks, "walks", this._foot(net, lat, lon, m, 0), { turn })).buffer);
  }
  _foot(net, lat, lon, m, now) {
    return () => { this.stage("foot.m", "u8", m); return this.x.on_foot(net, lat, lon, now); };
  }
  // The same for the finer map's points (fineMinutes; the tiles' streets first).
  async fineOnFoot(net, lat, lon, tiles, step, origin, m, blocks) {
    const out = await this._loading(net, blocks, "finer map's walks", () => {
      this.stage("fine.tiles", "i32", new Int32Array(tiles.flat()).buffer);
      this.stage("foot.m", "u8", m);
      return this.x.fine_on_foot(net, lat, lon, step, origin[0], origin[1]);
    });
    return new Int32Array(out.buffer);
  }
  // Loads the street blocks a click needs: those near it at once, then whatever
  // the walk reaches beyond (exact: query.rs Blocks). `blocks` from streetBlocks().
  async streets(net, lat, lon, blocks) {
    await this.prefetch(net, lat, lon, blocks);
    let ids = [];
    for (let round = 0; ; round++) {
      ids = ids.filter(b => !this.isLoaded(net, b));
      if (ids.length) for (const [b, bytes] of await blocks.fetch(ids)) {
        if (!this.isLoaded(net, b)) this.addBlock(net, b, bytes);
      }
      ids = this.need(net, lat, lon);
      if (!ids.length) return round;
      if (round > 50) throw new Error("streets: blocks keep missing");
    }
  }
  // The finer map (wasm.rs fine_need, fine_minutes; ticket #25): lattice tiles [[tx, ty], ...] of `step` m, the
  // grid's lower-left corner `origin` (EPSG:3035, manifest.net.lattice_origin).
  fineNeed(net, tiles, step, origin) {  // street blocks the tiles still need
    this.stage("fine.tiles", "i32", new Int32Array(tiles.flat()).buffer);
    const n = this.x.fine_need(net, step, origin[0], origin[1]);
    if (n < 0) throw this._error("finer map");
    return Array.from(new Uint32Array(this._bytes(this.x.out_ptr(), 4 * n).slice().buffer));
  }
  // `check`: called after each fetch, throws to give up (a newer request)
  async fineStreets(net, tiles, step, origin, blocks, check = () => {}) {  // loads them: around the points, then their walks
    for (let round = 0; ; round++) {
      const ids = this.fineNeed(net, tiles, step, origin).filter(b => !this.isLoaded(net, b));
      if (!ids.length) return round;
      const got = await blocks.fetch(ids);
      check();
      for (const [b, bytes] of got) {
        if (!this.isLoaded(net, b)) this.addBlock(net, b, bytes);
      }
      if (round > 10) throw new Error("finer map: blocks keep missing");
    }
  }
  // Minutes to the tiles' points (Uint8Array, 255 = not within the trip limit), tiles one after the other. The timed
  // rider's (setTimed, a timetable with a planner; ticket #60): then the points' trip counts and their minutes by rank
  // 1..7, as travelTimes' timed bytes (fineKeep).
  fineMinutes(net, transit, lat, lon, fromTime, tiles, step, origin) {
    this.stage("fine.tiles", "i32", new Int32Array(tiles.flat()).buffer);
    const n = this.x.fine_minutes(net, transit, lat, lon, fromTime, step, origin[0], origin[1]);
    if (n < 0) throw this._error("finer map");
    return this._bytes(this.x.out_ptr(), this.x.out_len()).slice();
  }
  // The same in slices, to share the worker: fineStart, then fineRun(ms) until it gives the minutes (null: not yet).
  fineStart(net, transit, lat, lon, fromTime, tiles, step, origin) {
    this.stage("fine.tiles", "i32", new Int32Array(tiles.flat()).buffer);
    const n = this.x.fine_start(net, transit, lat, lon, fromTime, step, origin[0], origin[1]);
    if (n < 0) throw this._error("finer map");
    this._fineN = n;
  }
  fineRun(budgetMs) {
    const r = this.x.fine_run(budgetMs);
    if (r < 0) throw this._error("finer map");
    return r ? this._bytes(this.x.out_ptr(), this.x.out_len()).slice() : null;
  }
  fineCancel() { this.x.fine_cancel(); }
  // A timed finer map against a compared network (wasm.rs fine_keep: answer.rs keep_timed, as the 200 m map's): the
  // timed bytes of both (fineMinutes) for `n` points -> this network's minutes over as many trips as the other has.
  fineKeep(own, other, n) {
    const ranks = new Uint8Array(8 * n);
    ranks.set(own.subarray(0, n));
    ranks.set(own.subarray(2 * n, 9 * n), n);
    this.stage("keep.ranks", "u8", ranks);
    this.stage("keep.counts", "u8", own.slice(n, 2 * n));
    this.stage("keep.ref_counts", "u8", other.slice(n, 2 * n));
    if (this.x.fine_keep(n) < 0) throw this._error("finer map");
    return this._bytes(this.x.out_ptr(), n).slice();
  }
  // A day's timetable; `member`: the network's bit in a master network's masks (0 alone). The master's day is
  // decoded once for all its networks, every member's transfers and patterns with their bits (wasm.rs
  // TransitCore): another network of the master stages nothing. `real`: with the delays (manifest.stretch, each
  // pattern's gaps and rides multiplied: stretch.rs).
  async transit(manifest, day, read, member = manifest.member ?? 0, real = false) {
    const t = manifest.transit[day], w = real && manifest.stretch;
    const key = t.files["transit.arrival_codes"].path + (w ? "|real" : "");
    const own = w ? { ...t.files, "stretch.gaps": w.gaps, "stretch.ride": w.ride } : t.files;
    const files = await this._fetchFor(own, Object.keys(own), read, () => true,
                                       () => this._has("transit_has_core", key));
    for (const f of files) { this._stageFile(read, f[0], own[f[0]], f[1]); f[1] = null; }  // no await from here
    this._strings("transit.core", [key]);
    const h = this.x.transit_build(t.n_stops, member, manifest.net.transfer_mm_per_s);
    if (!h) throw this._error("timetable");
    return h;
  }
  without(transit, offMask) {  // a copy without the patterns flagged (Uint8Array, one per pattern)
    this.stage("off", "u8", offMask);
    const h = this.x.transit_without(transit);
    if (!h) throw this._error("modes");
    return h;
  }
  // Departures searched every `step` seconds (60: exact; more: a quicker preview, the window sampled).
  setStep(net, step) { if (!this.x.net_set_step(net, step)) throw this._error("step"); }
  // The reduction over the window (wasm.rs net_set_percentile): timed (a departure timed to the timetable), or the median.
  setTimed(net, timed) { if (!this.x.net_set_percentile(net, timed ? 0 : this.percentile)) throw this._error("percentile"); }
  // The last query's phases, ms (wasm.rs timing).
  timings() { return { access: this.x.timing(0), search: this.x.timing(1), propagation: this.x.timing(2) }; }
  freeTransit(h) { this.x.transit_free(h); }
  freeNetwork(h) { this.x.net_free(h); }  // its timetables are freed separately
  memoryBytes() { return this.x.memory.buffer.byteLength; }
  // Minutes to every grid cell (Uint8Array, 255 = not within the trip limit). Timed (setTimed): { m, counts, ranks },
  // the cells' trip counts and the minutes by rank 1..7 (wasm.rs travel_times; worker.js keepTimed).
  travelTimes(net, transit, lat, lon, fromTime, timed = false) {
    const n = this.x.travel_times(net, transit, lat, lon, fromTime);
    if (n < 0) throw this._error("isochrone");
    if (!timed) return this._bytes(this.x.out_ptr(), n).slice();
    const b = this._bytes(this.x.out_ptr(), 9 * n).slice();
    return { m: b.subarray(0, n), counts: b.subarray(n, 2 * n), ranks: [1, 2, 3, 4, 5, 6, 7].map(j => b.subarray((j + 1) * n, (j + 2) * n)) };
  }
  // A click's search alone, kept for its hover routes (wasm.rs net_search: the timed rider's when timed); false: not
  // linked.
  search(net, transit, lat, lon, fromTime) {
    const r = this.x.net_search(net, transit, lat, lon, fromTime);
    if (r < 0) throw this._error("search");
    return r > 0;
  }
  // A timed route against a compared network: its trip counts per cell (Uint8Array) bound the median's trips
  // (propagation.rs timed_pick_keep); null: alone.
  setKeep(counts) {
    if (counts) this.stage("keep", "u8", counts);
    if (!this.x.set_keep()) throw this._error("keep");
  }
  // Line tags of a timetable's patterns (Int32Array: a heavy line's id or -1), for travelTimesTagged.
  setTags(transit, ptags) {
    this.stage("ptags", "i32", new Uint8Array(ptags.buffer, ptags.byteOffset, ptags.byteLength));
    if (!this.x.transit_set_tags(transit)) throw this._error("line tags");
  }
  // The timed rider's planner (wasm.rs planner_build, ticket #60) for a master network's timetables: its files
  // (manifest.planner: offsets, targets, secs, rules) as [name, dtype, decoded bytes] and the master's stop count.
  // Returns a handle for setPlanner.
  planner(nStops, files) {
    for (const [name, dtype, bytes] of files) this.stage(`planner.${name}`, dtype, bytes);
    const h = this.x.planner_build(nStops);
    if (!h) throw this._error("planner");
    return h;
  }
  // A timetable's timed maps and routes become the timed rider's (0: the timed pick over the minutes again).
  setPlanner(transit, planner) { if (!this.x.transit_set_planner(transit, planner)) throw this._error("planner"); }
  freePlanner(h) { this.x.planner_free(h); }  // the timetables set with it keep it until they are freed
  // travelTimes and each cell's line tag (Uint16Array; bundle.Bundle.travel_times_tagged).
  travelTimesTagged(net, transit, lat, lon, fromTime) {
    const n = this.x.travel_times_tagged(net, transit, lat, lon, fromTime);
    if (n < 0) throw this._error("isochrone");
    const b = this._bytes(this.x.out_ptr(), 3 * n).slice();
    return { m: b.subarray(0, n), tags: new Uint16Array(b.slice(n, 3 * n).buffer) };  // n may be odd: copied to align
  }
  // The journey to a cell at the median minute (query.rs Route). `walks`: on foot all the way when sooner (as the minutes once
  // `walks` or `onFoot` are in).
  async route(net, transit, lat, lon, fromTime, cell, blocks, walks = true) {
    const v = new Int32Array((await this._loading(net, blocks, "route",
      () => this.x.route(net, transit, lat, lon, fromTime, cell, walks ? 1 : 0))).buffer);
    const legs = [];
    for (let i = 0; i < v[4]; i++) {
      const [pattern, board, alight, boardTime, alightTime] = v.subarray(5 + 5 * i, 10 + 5 * i);
      legs.push({ pattern, board, alight, boardTime, alightTime });
    }
    return { minutes: v[0] < 0 ? null : v[0], departure: v[1], walkOnly: !!v[2], exact: v[3] < 0 ? undefined : !!v[3], legs };
  }

  // ---- the query layer (answer.rs, the live server's own code) ----
  _strings(name, list) {  // UTF-8, each string followed by a NUL (wasm.rs strings)
    this.stage(name, "u8", enc.encode(list.map(x => `${x ?? ""}\0`).join("")));
  }
  _view(a) { return new Uint8Array(a.buffer, a.byteOffset, a.byteLength); }  // a typed array's bytes, for `stage`
  // A network's lines (answer.rs Lines): the export's lines (route per pattern, names, types, colours, stop names)
  // and each pattern's mode (an index into lines.modes, bundle.MODES).
  lines(L, patternMode) {
    this.stage("lines.pattern_route", "i32", new Int32Array(L.pattern_route).buffer);
    this.stage("lines.pattern_mode", "u8", patternMode);
    this.stage("lines.route_type", "i32", new Int32Array(L.route_type).buffer);
    this._strings("lines.route_name", L.route_name);
    this._strings("lines.route_color", L.route_color);
    this._strings("lines.stop_name", L.stop_name);
    const h = this.x.lines_build();
    if (!h) throw this._error("lines");
    return h;
  }
  freeLines(h) { this.x.lines_free(h); }
  // Per pattern its rail line or -1 (Lines.pattern_tags), for setTags.
  patternTags(lines) {
    const n = this.x.lines_pattern_tags(lines);
    if (n < 0) throw this._error("line tags");
    return new Int32Array(this._bytes(this.x.out_ptr(), 4 * n).slice().buffer);
  }
  // Residents then jobs per grid point (Float64Array), for the reach curves.
  setWeights(w) {
    this.stage("weights", "f64", this._view(w));
    if (!this.x.set_weights()) throw this._error("weights");
  }
  // The timetable date (yyyymmdd) of a departure at `secs` on the representative day `day` (yyyymmdd): the night rule.
  departureDate(day, secs) { return this.x.departure_date(day, secs); }
  // A click's answer (answer.rs answer): a = { m, counts?, ranks? (rows 1..7), tags? } of the network shown, b = { m,
  // counts? } of the compared one or null, ask = { scenario, ref, off, date, secs, timed }. -> { body, meta, kept }:
  // the body (Uint8Array), the meta without this side's timings, whether the minutes kept b's trip counts.
  answer(lines, a, b, ask) {
    this.stage("answer.m", "u8", a.m);
    if (a.counts) this.stage("answer.counts", "u8", a.counts);
    if (a.ranks) {
      const r = new Uint8Array(a.ranks.length * a.m.length);
      a.ranks.forEach((row, i) => r.set(row, i * a.m.length));
      this.stage("answer.ranks", "u8", r);
    }
    if (a.tags) this.stage("answer.tags", "u16", this._view(a.tags));
    if (b) {
      this.stage("answer.ref_m", "u8", b.m);
      if (b.counts) this.stage("answer.ref_counts", "u8", b.counts);
      this._strings("answer.ref", [ask.ref]);
    }
    this._strings("answer.scenario", [ask.scenario]);
    this._strings("answer.off", ask.off);
    const n = this.x.answer(lines, ask.date, ask.secs, ask.timed ? 1 : 0);
    if (n < 0) throw this._error("answer");
    const all = this._bytes(this.x.out_ptr(), this.x.out_len()).slice();
    return { body: all.slice(0, n), meta: JSON.parse(dec.decode(all.subarray(n))), kept: !!this.x.answer_kept() };
  }
  // The same named as the hover box reads it (answer.rs route_json). `set`: called before the engine is asked, for what the
  // query relies on (setTimed, setKeep), and `unset` after.
  async routeNamed(net, transit, lat, lon, fromTime, cell, lines, blocks, walks = true, set = () => {}, unset = () => {}) {
    return JSON.parse(dec.decode(await this._loading(net, blocks, "route", () => {
      set();
      try { return this.x.route_named(net, transit, lat, lon, fromTime, cell, lines, walks ? 1 : 0); } finally { unset(); }
    })));
  }

  // ---- the trip detail (ticket #75) ----
  // Every departure minute's journey to a cell, or the timed rider's trips, as the panel reads them (wasm.rs detail, answer.rs
  // detail_json). `set` and `unset` as routeNamed's.
  async detail(net, transit, lat, lon, fromTime, cell, lines, blocks, set = () => {}, unset = () => {}) {
    return JSON.parse(dec.decode(await this._loading(net, blocks, "trip detail", () => {
      set();
      try { return this.x.detail(net, transit, lat, lon, fromTime, cell, lines); } finally { unset(); }
    })));
  }
  // The points of the streets whose blocks leave them out (static_site shapes_file, its .brotli bytes), to draw the walks.
  setShapes(bytes) {
    this.stageBrotli("detail.shapes", "i32", bytes);
    if (!this.x.set_shapes()) throw this._error("streets' shapes");
  }
  // The walks of one of them (wasm.rs detail_walks): to stop `first` and from stop `last`, or on foot all the way (`first`
  // -1). `at`: the cell's column and row on the lattice from `origin`; `entrances`: the network's, their latitudes and
  // longitudes (Float64Array).
  async detailWalks(net, lat, lon, cell, first, last, at, origin, entrances, blocks) {
    return JSON.parse(dec.decode(await this._loading(net, blocks, "walks", () => {
      this.stage("detail.entrance_lat", "f64", this._view(entrances[0]));
      this.stage("detail.entrance_lon", "f64", this._view(entrances[1]));
      return this.x.detail_walks(net, lat, lon, cell, first, last, at[0], at[1], origin[0], origin[1]);
    }, { forWalks: false })));
  }
}
