//! OSM PBF files as osm-lib's `PBFInput` reads them (R5 v7.5): a file of blobs (raw or zlib), primitive blocks of
//! dense or plain nodes and ways. Relations are skipped: the street layer reads none once park-and-ride and turn
//! restrictions are left out (ticket #45). Coordinates as osmpbf's `BinaryParser.parseLat`
//! (`(granularity * raw + offset) * 1e-9`, in long then double), then osm-lib's `Node.setLatLon` (`(int) (deg * 1e7)`).
//! Strings decoded as protobuf's `toStringUtf8` (malformed bytes replaced).

use std::io::Read;

/// A protobuf message being read.
pub(crate) struct Pb<'a> {
    b: &'a [u8],
    i: usize,
}

impl<'a> Pb<'a> {
    pub(crate) fn new(b: &'a [u8]) -> Self {
        Pb { b, i: 0 }
    }

    pub(crate) fn done(&self) -> bool {
        self.i >= self.b.len()
    }

    pub(crate) fn varint(&mut self) -> Result<u64, String> {
        let mut v = 0u64;
        for shift in (0..64).step_by(7) {
            let Some(&byte) = self.b.get(self.i) else { return Err("pbf: truncated varint".into()) };
            self.i += 1;
            v |= u64::from(byte & 0x7f) << shift;
            if byte & 0x80 == 0 {
                return Ok(v);
            }
        }
        Err("pbf: varint too long".into())
    }

    /// The next field's number and wire type.
    pub(crate) fn key(&mut self) -> Result<(u64, u8), String> {
        let k = self.varint()?;
        Ok((k >> 3, (k & 7) as u8))
    }

    pub(crate) fn bytes(&mut self) -> Result<&'a [u8], String> {
        let n = self.varint()? as usize;
        let end = self.i.checked_add(n).filter(|&e| e <= self.b.len()).ok_or("pbf: truncated field")?;
        let s = &self.b[self.i..end];
        self.i = end;
        Ok(s)
    }

    pub(crate) fn skip(&mut self, wire: u8) -> Result<(), String> {
        match wire {
            0 => {
                self.varint()?;
            }
            1 => self.i += 8,
            2 => {
                self.bytes()?;
            }
            5 => self.i += 4,
            w => return Err(format!("pbf: wire type {w} not supported")),
        }
        if self.i > self.b.len() {
            return Err("pbf: truncated field".into());
        }
        Ok(())
    }

    /// A repeated varint field, packed (wire type 2) or not (0).
    fn varints(&mut self, wire: u8, out: &mut impl FnMut(u64)) -> Result<(), String> {
        match wire {
            0 => out(self.varint()?),
            2 => {
                let mut p = Pb::new(self.bytes()?);
                while !p.done() {
                    out(p.varint()?);
                }
            }
            w => return Err(format!("pbf: wire type {w} for a varint field")),
        }
        Ok(())
    }
}

fn zigzag(v: u64) -> i64 {
    ((v >> 1) as i64) ^ -((v & 1) as i64)
}

/// The blobs of a PBF file, in file order: (type, Blob message).
pub fn blobs(file: &[u8]) -> Result<Vec<(String, &[u8])>, String> {
    let mut out = Vec::new();
    let mut i = 0usize;
    while i < file.len() {
        let head = file.get(i..i + 4).ok_or("pbf: truncated blob header length")?;
        let n = u32::from_be_bytes(head.try_into().unwrap()) as usize;
        i += 4;
        let header = file.get(i..i + n).ok_or("pbf: truncated blob header")?;
        i += n;
        let (mut kind, mut size) = (String::new(), 0usize);
        let mut p = Pb::new(header);
        while !p.done() {
            match p.key()? {
                (1, 2) => kind = String::from_utf8_lossy(p.bytes()?).into_owned(),
                (3, 0) => size = p.varint()? as usize,
                (_, w) => p.skip(w)?,
            }
        }
        let blob = file.get(i..i + size).ok_or("pbf: truncated blob")?;
        i += size;
        out.push((kind, blob));
    }
    Ok(out)
}

/// A Blob message's data, inflated.
pub fn inflate(blob: &[u8]) -> Result<Vec<u8>, String> {
    let (mut raw, mut zlib, mut raw_size) = (None, None, 0usize);
    let mut p = Pb::new(blob);
    while !p.done() {
        match p.key()? {
            (1, 2) => raw = Some(p.bytes()?),
            (2, 0) => raw_size = p.varint()? as usize,
            (3, 2) => zlib = Some(p.bytes()?),
            (f @ 4..=7, _) => return Err(format!("pbf: blob compression (field {f}) not supported, only zlib")),
            (_, w) => p.skip(w)?,
        }
    }
    if let Some(r) = raw {
        return Ok(r.to_vec());
    }
    let z = zlib.ok_or("pbf: blob without data")?;
    let mut out = Vec::with_capacity(raw_size);
    flate2::read::ZlibDecoder::new(z).read_to_end(&mut out).map_err(|e| format!("pbf: zlib: {e}"))?;
    Ok(out)
}

/// osm-lib's check of an OSMHeader block: only the features it parses may be required.
pub fn check_header(data: &[u8]) -> Result<(), String> {
    let mut p = Pb::new(data);
    while !p.done() {
        match p.key()? {
            (4, 2) => {
                let f = String::from_utf8_lossy(p.bytes()?).into_owned();
                if f != "OsmSchema-V0.6" && f != "DenseNodes" {
                    return Err(format!("pbf: file requires unknown feature: {f}"));
                }
            }
            (_, w) => p.skip(w)?,
        }
    }
    Ok(())
}

/// One OSM node as osm-lib stores it: its id, fixed-point coordinates and tags (string table indices).
pub struct Node<'t> {
    pub id: i64,
    pub fixed_lat: i32,
    pub fixed_lon: i32,
    pub tags: &'t [(u32, u32)],
}

/// One OSM way: its id, tags (string table indices) and node ids.
pub struct Way<'t> {
    pub id: i64,
    pub tags: &'t [(u32, u32)],
    pub refs: &'t [i64],
}

/// What a primitive block holds, handed over element by element in block order.
pub trait Visit {
    fn node(&mut self, strings: &[String], n: &Node<'_>);
    fn way(&mut self, strings: &[String], w: &Way<'_>);
}

/// Read an OSMData block (inflated), calling `v` for each node and way in order (per group: plain nodes, ways,
/// relations, dense nodes, as osmpbf's `BinaryParser.parse`).
pub fn read_block(data: &[u8], v: &mut impl Visit) -> Result<(), String> {
    let (mut strings, mut groups) = (Vec::new(), Vec::new());
    let (mut granularity, mut lat_offset, mut lon_offset) = (100i64, 0i64, 0i64);
    let mut p = Pb::new(data);
    while !p.done() {
        match p.key()? {
            (1, 2) => {
                let mut s = Pb::new(p.bytes()?);
                while !s.done() {
                    match s.key()? {
                        (1, 2) => strings.push(String::from_utf8_lossy(s.bytes()?).into_owned()),
                        (_, w) => s.skip(w)?,
                    }
                }
            }
            (2, 2) => groups.push(p.bytes()?),
            (17, 0) => granularity = p.varint()? as i32 as i64,
            (19, 0) => lat_offset = p.varint()? as i64,
            (20, 0) => lon_offset = p.varint()? as i64,
            (_, w) => p.skip(w)?,
        }
    }
    let fixed = |raw: i64, offset: i64| -> i32 {
        let deg = (granularity.wrapping_mul(raw).wrapping_add(offset)) as f64 * 0.000000001;
        (deg * 1e7) as i32
    };
    let mut tags: Vec<(u32, u32)> = Vec::new();
    let (mut keys, mut vals, mut refs) = (Vec::new(), Vec::new(), Vec::new());
    for g in groups {
        let (mut nodes, mut ways, mut dense) = (Vec::new(), Vec::new(), None);
        let mut p = Pb::new(g);
        while !p.done() {
            match p.key()? {
                (1, 2) => nodes.push(p.bytes()?),
                (2, 2) => dense = Some(p.bytes()?),
                (3, 2) => ways.push(p.bytes()?),
                (_, w) => p.skip(w)?,
            }
        }
        let check = |i: u32, strings: &Vec<String>| -> Result<(), String> {
            if (i as usize) < strings.len() { Ok(()) } else { Err(format!("pbf: string {i} out of the table")) }
        };
        for n in nodes {
            let (mut id, mut lat, mut lon) = (0i64, 0i64, 0i64);
            keys.clear();
            vals.clear();
            let mut q = Pb::new(n);
            while !q.done() {
                match q.key()? {
                    (1, 0) => id = zigzag(q.varint()?),
                    (2, w) => q.varints(w, &mut |x| keys.push(x as u32))?,
                    (3, w) => q.varints(w, &mut |x| vals.push(x as u32))?,
                    (8, 0) => lat = zigzag(q.varint()?),
                    (9, 0) => lon = zigzag(q.varint()?),
                    (_, w) => q.skip(w)?,
                }
            }
            if keys.len() != vals.len() {
                return Err(format!("pbf: node {id} has {} keys and {} values", keys.len(), vals.len()));
            }
            tags.clear();
            for (&k, &v) in keys.iter().zip(&vals) {
                check(k, &strings)?;
                check(v, &strings)?;
                tags.push((k, v));
            }
            let node = Node { id, fixed_lat: fixed(lat, lat_offset), fixed_lon: fixed(lon, lon_offset), tags: &tags };
            v.node(&strings, &node);
        }
        for w in ways {
            let mut id = 0i64;
            keys.clear();
            vals.clear();
            refs.clear();
            let mut q = Pb::new(w);
            while !q.done() {
                match q.key()? {
                    (1, 0) => id = q.varint()? as i64,
                    (2, w) => q.varints(w, &mut |x| keys.push(x as u32))?,
                    (3, w) => q.varints(w, &mut |x| vals.push(x as u32))?,
                    (8, w) => {
                        let mut r = 0i64;
                        q.varints(w, &mut |x| {
                            r = r.wrapping_add(zigzag(x));
                            refs.push(r);
                        })?
                    }
                    (_, w) => q.skip(w)?,
                }
            }
            if keys.len() != vals.len() {
                return Err(format!("pbf: way {id} has {} keys and {} values", keys.len(), vals.len()));
            }
            tags.clear();
            for (&k, &v) in keys.iter().zip(&vals) {
                check(k, &strings)?;
                check(v, &strings)?;
                tags.push((k, v));
            }
            v.way(&strings, &Way { id, tags: &tags, refs: &refs });
        }
        if let Some(d) = dense {
            let (mut ids, mut lats, mut lons, mut kv) = (Vec::new(), Vec::new(), Vec::new(), Vec::new());
            let mut q = Pb::new(d);
            while !q.done() {
                match q.key()? {
                    (1, w) => q.varints(w, &mut |x| ids.push(zigzag(x)))?,
                    (8, w) => q.varints(w, &mut |x| lats.push(zigzag(x)))?,
                    (9, w) => q.varints(w, &mut |x| lons.push(zigzag(x)))?,
                    (10, w) => q.varints(w, &mut |x| kv.push(x as u32))?,
                    (_, w) => q.skip(w)?,
                }
            }
            if lats.len() != ids.len() || lons.len() != ids.len() {
                return Err("pbf: dense nodes with unequal id, lat and lon counts".into());
            }
            let (mut id, mut lat, mut lon, mut k) = (0i64, 0i64, 0i64, 0usize);
            for n in 0..ids.len() {
                id = id.wrapping_add(ids[n]);
                lat = lat.wrapping_add(lats[n]);
                lon = lon.wrapping_add(lons[n]);
                tags.clear();
                if !kv.is_empty() {
                    loop {
                        let key = *kv.get(k).ok_or("pbf: dense keys_vals truncated")?;
                        if key == 0 {
                            break;
                        }
                        let val = *kv.get(k + 1).ok_or("pbf: dense keys_vals truncated")?;
                        check(key, &strings)?;
                        check(val, &strings)?;
                        tags.push((key, val));
                        k += 2;
                    }
                    k += 1;
                }
                let node = Node { id, fixed_lat: fixed(lat, lat_offset), fixed_lon: fixed(lon, lon_offset), tags: &tags };
                v.node(&strings, &node);
            }
        }
    }
    Ok(())
}

#[cfg(test)]
pub(crate) mod tests {
    //! A PBF writer for tests: just what `read_block` reads.

    fn varint(out: &mut Vec<u8>, mut v: u64) {
        while v >= 0x80 {
            out.push((v as u8) | 0x80);
            v >>= 7;
        }
        out.push(v as u8);
    }

    fn key(out: &mut Vec<u8>, field: u64, wire: u64) {
        varint(out, (field << 3) | wire);
    }

    fn bytes(out: &mut Vec<u8>, field: u64, b: &[u8]) {
        key(out, field, 2);
        varint(out, b.len() as u64);
        out.extend_from_slice(b);
    }

    fn zz(v: i64) -> u64 {
        ((v << 1) ^ (v >> 63)) as u64
    }

    fn packed(field: u64, vals: impl Iterator<Item = u64>, out: &mut Vec<u8>) {
        let mut b = Vec::new();
        for v in vals {
            varint(&mut b, v);
        }
        bytes(out, field, &b);
    }

    /// Nodes (id, lat, lon in degrees, tags) and ways (id, tags, refs).
    pub(crate) type TestNode<'a> = (i64, f64, f64, Vec<(&'a str, &'a str)>);
    pub(crate) type TestWay<'a> = (i64, Vec<(&'a str, &'a str)>, Vec<i64>);

    /// A PBF file of one header block and one data block: dense nodes, then ways (zlib-compressed blobs).
    pub(crate) fn write(nodes: &[TestNode<'_>], ways: &[TestWay<'_>]) -> Vec<u8> {
        use std::io::Write;
        let mut strings: Vec<String> = vec![String::new()];
        let mut sid = |s: &str| -> u64 {
            if let Some(i) = strings.iter().position(|x| x == s) {
                return i as u64;
            }
            strings.push(s.to_string());
            (strings.len() - 1) as u64
        };
        let mut dense = Vec::new();
        let (mut pid, mut plat, mut plon) = (0i64, 0i64, 0i64);
        let (mut ids, mut lats, mut lons, mut kv) = (Vec::new(), Vec::new(), Vec::new(), Vec::new());
        for (id, lat, lon, tags) in nodes {
            let (la, lo) = ((lat * 1e7).round() as i64, (lon * 1e7).round() as i64);
            ids.push(zz(id - pid));
            lats.push(zz(la - plat));
            lons.push(zz(lo - plon));
            (pid, plat, plon) = (*id, la, lo);
            for (k, v) in tags {
                kv.push(sid(k));
                kv.push(sid(v));
            }
            kv.push(0);
        }
        packed(1, ids.into_iter(), &mut dense);
        packed(8, lats.into_iter(), &mut dense);
        packed(9, lons.into_iter(), &mut dense);
        packed(10, kv.into_iter(), &mut dense);
        let mut group_nodes = Vec::new();
        bytes(&mut group_nodes, 2, &dense);
        let mut group_ways = Vec::new();
        for (id, tags, refs) in ways {
            let mut w = Vec::new();
            key(&mut w, 1, 0);
            varint(&mut w, *id as u64);
            packed(2, tags.iter().map(|t| sid(t.0)).collect::<Vec<_>>().into_iter(), &mut w);
            packed(3, tags.iter().map(|t| sid(t.1)).collect::<Vec<_>>().into_iter(), &mut w);
            let mut prev = 0i64;
            packed(8, refs.iter().map(|&r| { let d = r - prev; prev = r; zz(d) }), &mut w);
            bytes(&mut group_ways, 3, &w);
        }
        let mut block = Vec::new();
        let mut table = Vec::new();
        for s in &strings {
            bytes(&mut table, 1, s.as_bytes());
        }
        bytes(&mut block, 1, &table);
        bytes(&mut block, 2, &group_nodes);
        bytes(&mut block, 2, &group_ways);
        key(&mut block, 17, 0);
        varint(&mut block, 100);
        let mut header = Vec::new();
        bytes(&mut header, 4, b"OsmSchema-V0.6");
        bytes(&mut header, 4, b"DenseNodes");
        let mut file = Vec::new();
        for (kind, data) in [("OSMHeader", header), ("OSMData", block)] {
            let mut z = flate2::write::ZlibEncoder::new(Vec::new(), flate2::Compression::default());
            z.write_all(&data).unwrap();
            let mut blob = Vec::new();
            key(&mut blob, 2, 0);
            varint(&mut blob, data.len() as u64);
            bytes(&mut blob, 3, &z.finish().unwrap());
            let mut bh = Vec::new();
            bytes(&mut bh, 1, kind.as_bytes());
            key(&mut bh, 3, 0);
            varint(&mut bh, blob.len() as u64);
            file.extend_from_slice(&(bh.len() as u32).to_be_bytes());
            file.extend_from_slice(&bh);
            file.extend_from_slice(&blob);
        }
        file
    }

    struct Collect(Vec<(i64, i32, i32, Vec<(String, String)>)>, Vec<(i64, Vec<(String, String)>, Vec<i64>)>);

    impl super::Visit for Collect {
        fn node(&mut self, s: &[String], n: &super::Node<'_>) {
            let t = n.tags.iter().map(|&(k, v)| (s[k as usize].clone(), s[v as usize].clone())).collect();
            self.0.push((n.id, n.fixed_lat, n.fixed_lon, t));
        }
        fn way(&mut self, s: &[String], w: &super::Way<'_>) {
            let t = w.tags.iter().map(|&(k, v)| (s[k as usize].clone(), s[v as usize].clone())).collect();
            self.1.push((w.id, t, w.refs.to_vec()));
        }
    }

    #[test]
    fn reads_what_it_wrote() {
        let f = write(
            &[(5, 48.8566, 2.3522, vec![]), (9, -0.0000001, -2.5, vec![("highway", "traffic_signals")])],
            &[(7, vec![("highway", "footway"), ("name", "Rue")], vec![9, 5, 9])],
        );
        let bl = super::blobs(&f).unwrap();
        assert_eq!(bl.iter().map(|b| b.0.as_str()).collect::<Vec<_>>(), ["OSMHeader", "OSMData"]);
        super::check_header(&super::inflate(bl[0].1).unwrap()).unwrap();
        let mut c = Collect(vec![], vec![]);
        super::read_block(&super::inflate(bl[1].1).unwrap(), &mut c).unwrap();
        // osm-lib's fixed degrees: (int) (deg * 1e7) of deg = (100 * raw) * 1e-9, raw in units of 100 nanodegrees
        let fixed = |raw: i64| ((100 * raw) as f64 * 1e-9 * 1e7) as i32;
        assert_eq!(c.0[0].0, 5);
        assert_eq!((c.0[0].1, c.0[0].2), (fixed(488566000), fixed(23522000)));
        assert_eq!(c.0[1].3, vec![("highway".to_string(), "traffic_signals".to_string())]);
        assert_eq!((c.0[1].1, c.0[1].2), (fixed(-1), fixed(-25000000)));
        assert_eq!(c.1[0].0, 7);
        assert_eq!(c.1[0].2, vec![9, 5, 9]);
        assert_eq!(c.1[0].1[1], ("name".to_string(), "Rue".to_string()));
    }
}
