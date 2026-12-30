//! gnu.trove 3.0.3's `TIntIntHashMap` (the version R5 v7.5 ships), as far as R5's results depend on its iteration
//! order: where R5 keeps the first of equal candidates met while iterating one (`retainClosestStopsOnPatterns`).
//!
//! Open addressing over a prime-sized table (`PrimeFinder`), the key itself as hash, double hashing
//! (`probe = 1 + hash % (length - 2)`, stepping down), growth to the next prime after twice the capacity when the size
//! passes `capacity * loadFactor`, re-insertion from the top slot down, removal marking the slot with automatic
//! compaction after `size * loadFactor` removals, iteration from the top slot down (`forEachEntry`).

/// `PrimeFinder.primeCapacities`, sorted (as the class sorts it when loaded), dumped from R5's jar.
const PRIME_CAPACITIES: [i32; 245] = [
    3, 5, 7, 11, 17, 23, 31, 37, 43, 47, 67, 79, 89, 97, 137, 163, 179, 197, 277, 311, 331, 359, 379, 397, 433, 557,
    599, 631, 673, 719, 761, 797, 877, 953, 1039, 1117, 1201, 1277, 1361, 1439, 1523, 1597, 1759, 1907, 2081, 2237,
    2411, 2557, 2729, 2879, 3049, 3203, 3527, 3821, 4177, 4481, 4831, 5119, 5471, 5779, 6101, 6421, 7057, 7643,
    8363, 8963, 9677, 10243, 10949, 11579, 12203, 12853, 14143, 15287, 16729, 17929, 19373, 20507, 21911, 23159,
    24407, 25717, 28289, 30577, 33461, 35863, 38747, 41017, 43853, 46327, 48817, 51437, 56591, 61169, 66923, 71741,
    77509, 82037, 87719, 92657, 97649, 102877, 113189, 122347, 133853, 143483, 155027, 164089, 175447, 185323,
    195311, 205759, 226379, 244703, 267713, 286973, 310081, 328213, 350899, 370661, 390647, 411527, 452759, 489407,
    535481, 573953, 620171, 656429, 701819, 741337, 781301, 823117, 905551, 978821, 1070981, 1147921, 1240361,
    1312867, 1403641, 1482707, 1562611, 1646237, 1811107, 1957651, 2141977, 2295859, 2480729, 2625761, 2807303,
    2965421, 3125257, 3292489, 3622219, 3915341, 4283963, 4591721, 4961459, 5251529, 5614657, 5930887, 6250537,
    6584983, 7244441, 7830701, 8567929, 9183457, 9922933, 10503061, 11229331, 11861791, 12501169, 13169977,
    14488931, 15661423, 17135863, 18366923, 19845871, 21006137, 22458671, 23723597, 25002389, 26339969, 28977863,
    31322867, 34271747, 36733847, 39691759, 42012281, 44917381, 47447201, 50004791, 52679969, 57955739, 62645741,
    68543509, 73467739, 79383533, 84024581, 89834777, 94894427, 100009607, 105359939, 115911563, 125291483,
    137087021, 146935499, 158767069, 168049163, 179669557, 189788857, 200019221, 210719881, 231823147, 250582987,
    274174111, 293871013, 317534141, 336098327, 359339171, 379577741, 400038451, 421439783, 463646329, 501165979,
    548348231, 587742049, 635068283, 672196673, 718678369, 759155483, 800076929, 842879579, 927292699, 1002331963,
    1096696463, 1175484103, 1270136683, 1344393353, 1437356741, 1518310967, 1600153859, 1685759167, 1854585413,
    2004663929, 2147483647,
];

/// `PrimeFinder.nextPrime`.
fn next_prime(desired: i32) -> i32 {
    match PRIME_CAPACITIES.binary_search(&desired) {
        Ok(i) => PRIME_CAPACITIES[i],
        Err(i) => PRIME_CAPACITIES[i.min(PRIME_CAPACITIES.len() - 1)],
    }
}

/// `HashFunctions.fastCeil`.
fn fast_ceil(v: f32) -> i32 {
    let r = v as i32;
    if v - r as f32 > 0.0 { r + 1 } else { r }
}

const FREE: u8 = 0;
const FULL: u8 = 1;
const REMOVED: u8 = 2;

pub struct TroveIntIntMap {
    keys: Vec<i32>,
    values: Vec<i32>,
    states: Vec<u8>,
    size: i32,
    free: i32,
    max_size: i32,
    load_factor: f32,
    removes_remaining: i32,
}

impl TroveIntIntMap {
    /// `new TIntIntHashMap()`.
    pub fn new() -> Self {
        Self::with_capacity(10, 0.5)
    }

    /// `new TIntIntHashMap(initialCapacity, loadFactor, ...)`.
    pub fn with_capacity(initial: i32, load_factor: f32) -> Self {
        let wanted = fast_ceil(initial as f32 / load_factor);
        let mut m = TroveIntIntMap {
            keys: Vec::new(),
            values: Vec::new(),
            states: Vec::new(),
            size: 0,
            free: 0,
            max_size: 0,
            load_factor,
            removes_remaining: 0,
        };
        let capacity = next_prime(wanted) as usize;
        m.keys = vec![0; capacity];
        m.values = vec![0; capacity];
        m.states = vec![FREE; capacity];
        m.compute_max_size(capacity as i32);
        m.removes_remaining = (wanted as f32 * load_factor + 0.5) as i32;
        m
    }

    fn capacity(&self) -> i32 {
        self.states.len() as i32
    }

    fn compute_max_size(&mut self, capacity: i32) {
        self.max_size = (capacity - 1).min((capacity as f32 * self.load_factor) as i32);
        self.free = capacity - self.size;
    }

    /// `insertKey`: (slot, whether a free slot was used), the slot negated - 1 if the key is there already.
    fn insert_key(&mut self, val: i32) -> (i32, bool) {
        let length = self.states.len() as i32;
        let hash = val & 0x7fff_ffff;
        let mut index = hash % length;
        let mut state = self.states[index as usize];
        if state == FREE {
            self.put_key_at(index, val);
            return (index, true);
        }
        if state == FULL && self.keys[index as usize] == val {
            return (-index - 1, false);
        }
        let probe = 1 + hash % (length - 2);
        let loop_index = index;
        let mut first_removed = -1;
        loop {
            if state == REMOVED && first_removed == -1 {
                first_removed = index;
            }
            index -= probe;
            if index < 0 {
                index += length;
            }
            state = self.states[index as usize];
            if state == FREE {
                if first_removed != -1 {
                    self.put_key_at(first_removed, val);
                    return (first_removed, false);
                }
                self.put_key_at(index, val);
                return (index, true);
            }
            if state == FULL && self.keys[index as usize] == val {
                return (-index - 1, false);
            }
            if index == loop_index {
                break;
            }
        }
        assert!(first_removed != -1, "Trove map full");
        self.put_key_at(first_removed, val);
        (first_removed, false)
    }

    fn put_key_at(&mut self, index: i32, val: i32) {
        self.keys[index as usize] = val;
        self.states[index as usize] = FULL;
    }

    /// `index`: the key's slot, or -1.
    fn index(&self, key: i32) -> i32 {
        let length = self.states.len() as i32;
        let hash = key & 0x7fff_ffff;
        let mut index = hash % length;
        let state = self.states[index as usize];
        if state == FREE {
            return -1;
        }
        if state == FULL && self.keys[index as usize] == key {
            return index;
        }
        let probe = 1 + hash % (length - 2);
        let loop_index = index;
        loop {
            index -= probe;
            if index < 0 {
                index += length;
            }
            let state = self.states[index as usize];
            if state == FREE {
                return -1;
            }
            if key == self.keys[index as usize] && state != REMOVED {
                return index;
            }
            if index == loop_index {
                return -1;
            }
        }
    }

    pub fn put(&mut self, key: i32, value: i32) {
        let (index, used_free) = self.insert_key(key);
        if index < 0 {
            self.values[(-index - 1) as usize] = value;
            return;
        }
        self.values[index as usize] = value;
        // postInsertHook
        if used_free {
            self.free -= 1;
        }
        self.size += 1;
        if self.size > self.max_size || self.free == 0 {
            let new_capacity = if self.size > self.max_size { next_prime(self.capacity() << 1) } else { self.capacity() };
            self.rehash(new_capacity as usize);
            self.compute_max_size(self.capacity());
        }
    }

    pub fn get(&self, key: i32) -> Option<i32> {
        let i = self.index(key);
        (i >= 0).then(|| self.values[i as usize])
    }

    pub fn remove(&mut self, key: i32) {
        let i = self.index(key);
        if i < 0 {
            return;
        }
        self.states[i as usize] = REMOVED;
        self.size -= 1;
        self.removes_remaining -= 1;
        if self.removes_remaining <= 0 {
            // compact
            let wanted = (self.size + 1).max(fast_ceil(self.size as f32 / self.load_factor) + 1);
            self.rehash(next_prime(wanted) as usize);
            self.compute_max_size(self.capacity());
            self.removes_remaining = (self.size as f32 * self.load_factor + 0.5) as i32;
        }
    }

    fn rehash(&mut self, new_capacity: usize) {
        let old_keys = std::mem::replace(&mut self.keys, vec![0; new_capacity]);
        let old_values = std::mem::replace(&mut self.values, vec![0; new_capacity]);
        let old_states = std::mem::replace(&mut self.states, vec![FREE; new_capacity]);
        for i in (0..old_states.len()).rev() {
            if old_states[i] == FULL {
                let (index, _) = self.insert_key(old_keys[i]);
                self.values[index as usize] = old_values[i];
            }
        }
    }

    /// `forEachEntry`'s order: from the top slot down.
    pub fn entries(&self) -> impl Iterator<Item = (i32, i32)> + '_ {
        (0..self.states.len()).rev().filter(|&i| self.states[i] == FULL).map(|i| (self.keys[i], self.values[i]))
    }

    pub fn len(&self) -> usize {
        self.size as usize
    }

    pub fn is_empty(&self) -> bool {
        self.size == 0
    }
}

impl Default for TroveIntIntMap {
    fn default() -> Self {
        Self::new()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn primes() {
        assert_eq!(next_prime(20), 23);
        assert_eq!(next_prime(23), 23);
        assert_eq!(next_prime(107_018), 113_189);
    }

    /// The orders Java's TIntIntHashMap gives for the same operations (Order.java against R5's jar, 2026-12-19).
    #[test]
    fn same_order_as_trove() {
        let mut seed: u64 = 12345;
        let mut next = || {
            seed = seed.wrapping_mul(6364136223846793005).wrapping_add(1442695040888963407);
            (seed >> 33) as i32
        };
        let order = |m: &TroveIntIntMap| {
            let mut h: i64 = 0;
            for (k, v) in m.entries() {
                h = h.wrapping_mul(31).wrapping_add(i64::from(k).wrapping_mul(7)).wrapping_add(i64::from(v));
            }
            h
        };
        let mut m = TroveIntIntMap::new();
        for i in 0..300 {
            m.put(next() % 60000, i);
        }
        m.remove(next() % 60000);
        for _ in (0..300).step_by(7) {
            m.remove(next() % 60000);
        }
        assert_eq!((m.len(), order(&m)), (300, -7905864065137146899));
        let mut s = TroveIntIntMap::with_capacity(53509, 0.5);
        for i in 0..53509 {
            let k = if i % 97 == 0 { -1 } else { 1_600_000 + next() % 200_000 };
            s.put(k, i);
        }
        assert_eq!((s.len(), order(&s)), (46512, -7826497190243533703));
        let mut g = TroveIntIntMap::new();
        for i in 0..20000 {
            g.put(next() & 0xfffff, i);
        }
        assert_eq!((g.len(), order(&g)), (19810, 7197909379432961262));
    }

    #[test]
    fn grows_and_iterates_downwards() {
        let mut m = TroveIntIntMap::new();
        for k in 0..12 {
            m.put(k * 7, k);
        }
        assert_eq!(m.len(), 12);
        assert_eq!(m.capacity(), 47); // 23 holds 11, then the next prime after 46
        let keys: Vec<i32> = m.entries().map(|e| e.0).collect();
        let mut sorted = keys.clone();
        sorted.sort_by_key(|&k| std::cmp::Reverse(k % 47));
        assert_eq!(keys, sorted);
        m.remove(14);
        assert_eq!(m.get(14), None);
        assert_eq!(m.get(21), Some(3));
    }
}
