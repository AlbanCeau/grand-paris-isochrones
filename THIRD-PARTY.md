# Third-party code

The code in this repository is under the MIT licence (`LICENSE`). Parts of it are translated from other projects, so
that the engine gives the same results as [Conveyal R5](https://github.com/conveyal/r5). Their copyright notices and
licences follow, as those licences ask. Each translated Rust file names its source in its header.

The data the project reads keep their own licences: see the README's Licence section. The libraries that Cargo and uv
install are dependencies, not copied here, and come with their own licences.

| Source | Licence | What comes from it | Where |
|---|---|---|---|
| [Conveyal R5](https://github.com/conveyal/r5) v7.5 | MIT | The transit search (`FastRaptorWorker`), egress propagation, street walks, `findSplit` and its spatial index, the network build (`StreetLayer.loadFromOsm`, `associateStops`, `TransitLayer.loadFromGtfs`, `TransferFinder`), and R5's numbering of streets and stops | Most of `rust/idf_raptor`: `raptor.rs`, `paths.rs`, `propagation.rs`, `streets.rs`, `snap.rs`, `build/`, and the GPU shaders, which follow `raptor.rs` and `propagation.rs`. Also the Python modules that apply R5's rules on arrays (`netbuild.py`, `step_free.py`) |
| [Conveyal osm-lib](https://github.com/conveyal/osm-lib) | BSD 2-clause | How OSM PBF files are read (`PBFInput`), and node coordinates | `build/pbf.rs`, `build/osm.rs` |
| [Conveyal gtfs-lib](https://github.com/conveyal/gtfs-lib) | BSD 2-clause | How GTFS feeds are read (empty and malformed fields, duplicates, ordering), and stop time interpolation | `build/gtfs.rs`, `build/timetable.rs` |
| [Apache Commons Math](https://commons.apache.org/proper/commons-math/) 3.6.1 | Apache 2.0 | `FastMath.toRadians` and `FastMath.cos`, with their tables of constants | `snap.rs` |
| [JTS Topology Suite](https://github.com/locationtech/jts) | Eclipse Distribution Licence 1.0 | `LineSegment.segmentFraction` | `snap.rs` |
| GNU Trove 3.0.3 | LGPL 2.1 | The behaviour of `TIntIntHashMap` (probing, growth, removal, iteration order), rewritten in Rust because R5's transfers depend on that order | `build/trove.rs` |
| Colt (CERN), through Trove's `PrimeFinder` | Colt's licence, below | The table of prime capacities | `build/trove.rs` |
| [Source Sans 3](https://github.com/adobe-fonts/source-sans) (Adobe) | SIL Open Font Licence 1.1 | The map's font, its Latin subset inlined in the page | `src/idf_transit/templates/fonts/source-sans-3-latin.woff2`, with its licence in `source-sans-3-LICENSE.md` there |
| [Fira Sans](https://github.com/mozilla/Fira) | SIL Open Font Licence 1.1 | The station pages' font | `src/idf_transit/templates/fonts/`, with its licence in `OFL.txt` there |

Paths without a folder are under `rust/idf_raptor/src/`.

## Conveyal R5

```text
MIT License

Copyright (c) 2020-2025 Conveyal LLC

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Conveyal osm-lib and gtfs-lib

Both carry the same licence.

```text
Copyright (c) 2015, Conveyal
All rights reserved.

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are met:

* Redistributions of source code must retain the above copyright notice, this
  list of conditions and the following disclaimer.

* Redistributions in binary form must reproduce the above copyright notice,
  this list of conditions and the following disclaimer in the documentation
  and/or other materials provided with the distribution.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE
FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR
SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER
CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY,
OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
```

## Apache Commons Math

Licensed under the Apache License, Version 2.0: the full text is in `licenses/Apache-2.0.txt`. Its NOTICE file reads:

```text
Apache Commons Math
Copyright 2001-2016 The Apache Software Foundation

This product includes software developed at
The Apache Software Foundation (http://www.apache.org/).

This product includes software developed for Orekit by
CS Systèmes d'Information (http://www.c-s.fr/)
Copyright 2010-2012 CS Systèmes d'Information
```

## JTS Topology Suite

JTS is dual-licensed under the Eclipse Public License 2.0 and the Eclipse Distribution License 1.0. The formula used
here is taken under the latter:

```text
Eclipse Distribution License - v 1.0

Copyright (c) 2007, Eclipse Foundation, Inc. and its licensors.

All rights reserved.

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are met:

  Redistributions of source code must retain the above copyright notice, this
  list of conditions and the following disclaimer.

  Redistributions in binary form must reproduce the above copyright notice,
  this list of conditions and the following disclaimer in the documentation
  and/or other materials provided with the distribution.

  Neither the name of the Eclipse Foundation, Inc. nor the names of its
  contributors may be used to endorse or promote products derived from this
  software without specific prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" AND
ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED
WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT OWNER OR CONTRIBUTORS BE LIABLE FOR
ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES
(INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES;
LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON
ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
(INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF THIS
SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
```

## GNU Trove

```text
Copyright (c) 2001, Eric D. Friedman All Rights Reserved.
Copyright (c) 2009, Rob Eden All Rights Reserved.
Copyright (c) 2009, Jeff Randall All Rights Reserved.
```

Trove is under the GNU Lesser General Public License, version 2.1 or later.

## Colt, in Trove's PrimeFinder

```text
Copyright (c) 1999 CERN - European Organization for Nuclear Research.

Permission to use, copy, modify, distribute and sell this software
and its documentation for any purpose is hereby granted without fee,
provided that the above copyright notice appear in all copies and
that both that copyright notice and this permission notice appear in
supporting documentation. CERN makes no representations about the
suitability of this software for any purpose. It is provided "as is"
without expressed or implied warranty.
```
