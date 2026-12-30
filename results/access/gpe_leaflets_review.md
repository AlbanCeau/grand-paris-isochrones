# Grand Paris Express station leaflets: entrances and pedestrian links

Review of the Société des grands projets (SGP) documents listed in `results/access/gpe_leaflets.csv`, done on 2026-12-20. Each plan ("LOCALISATION DE LA FUTURE GARE") was read as an image, the text with `pdftotext`. Positions come from OpenStreetMap (extract `data/raw/osm/ile-de-france-latest.osm.pbf`: one pass for the works sites, entrances and footbridges of all 59 stations, a second pass for the street geometry of 7 stations where an entrance had to be placed against streets), or from the plan against named streets when nothing is mapped. Where a position comes from the plan, its precision is about 20 m and the `source` column says so.

What changed in the working tree (nothing committed):

- `corrections/gpe_extra_entrances.csv`: 10 new rows (8 stations).
- `corrections/gpe_entrances.csv`: 1 new row (Nanterre La Folie to the RER E).
- `results/access/gpe_leaflets.csv`: the "to check" rows checked (see the last section), two rows added (Orsay - Gif and CEA Saint-Aubin, whose plans are in the Palaiseau booklet).
- Rebuilt: the `gpe2031` feed and `data/processed/station_access.json`. Every changed page shows one row per entrance in the Grand Paris Express table, with the leaflet as the Source link.

Times below: "horizontal" is IDFM's rule (1.2 times the straight line to the station point at 0.947 m/s), "total" adds the platform's vertical time. For comparison, "at the station" is the project rule for the station-point entrance.

## Added

| Station | Table | Entrance | Position from | Straight line | Horizontal | Total (station point) |
|---|---|---|---|---|---|---|
| Sevran - Livry (GA05) | extra | accès nord (rue d'Estienne d'Orves) | OSM way 1583718495, the new station building north of the tracks (entrances nodes 14409809174, 14409809186) | 82 m | 1:43 | 3:03 (1:56) |
| Chelles (GA07) | extra | accès sud (rue de l'Espérance) | plan against OSM rue du Chemin de Fer and rue de l'Espérance, ±20 m | 115 m | 2:26 | 4:18 (2:28) |
| Champigny Centre (GA10) | extra | accès est (rue Jean Jaurès) | plan (20 m scale bar) against the Grande Ceinture rail bridge, rue Jean Jaurès, Salengro and rue du Cimetière, ±20 m | 118 m | 2:30 | 3:54 (2:00) |
| Le Vert de Maisons (GA13) | extra | accès ouest (rue de Naples) | OSM node 9107990607, the west end of the RER D underpass (IDFM's rue de Naples entrance is within 5 m) | 109 m | 2:18 | 4:38 (2:56) |
| Fort d'Issy - Vanves - Clamart (GA21) | extra | accès sud (boulevard des Frères Vigouroux) | plan against the works site way 1533564847 and the boulevard (way 25776912), ±20 m | 90 m | 1:54 | 3:38 (2:20) |
| Parc des Expositions (GA37) | extra | accès ouest (passerelle du RER B) | OSM way 1383732519, the works site north of the RER B station building where the plan lands the footbridge | 153 m | 3:14 | 4:10 (1:32) |
| Massy - Palaiseau (GA49) | extra | accès ouest (passerelle « le Lien » côté Vilmorin) | NW end node of OSM way 222040526 (Passerelle Atlantis-Vilmorin) | 150 m | 3:10 | 4:38 (2:04) |
| Massy - Palaiseau (GA49) | extra | accès est (passerelle « le Lien » côté Atlantis) | SE end node of the same way | 148 m | 3:07 | 4:35 (2:04) |
| Pont de Bondy (GA69) | extra | accès nord (passerelle sur le canal de l'Ourcq) | plan (20 m scale bar) against the canal and the tram T1 curve, ±20 m | 124 m | 2:37 | 4:09 (2:08) |
| Pont de Bondy (GA69) | extra | accès est (vers Bondy sous la N186) | plan against the canal's south bank and the Route de Stains carriageways, ±20 m | 84 m | 1:47 | 3:19 (2:08) |
| Nanterre La Folie (GA27) | entrances | station entrance to the RER E platform (IDFM:monomodalStopPlace:487011) | the station point, the link timed by the rule | 73 m to the platform point | 1:33 | 1:57 to the RER E platform |

All times are in line with IDFM's rule. Pont de Sèvres (north entrance) and Saint-Maur - Créteil (RER A) are unchanged.

## Station by station

Dates are the PDF creation dates, or the date printed on the leaflet when it has one.

**GA01 Le Bourget RER** (plaquette, March 2022). One station building west of the rail bridge (rue du Chevalier de la Barre), its accesses on its own faces. A "cheminement souterrain" leads to the RER B platform and on to place de la Grande Ceinture, south of the tracks. Nothing added: all accesses are at the station point (OSM works site way 690830934, 29 m). The model's 300 s transfer to the RER B (platform 272 m away, 24 m deep) is plausible. Depth 24 m, as in the model.

**GA02 Le Blanc-Mesnil** (fascicule, Feb. 2025, the 2020 plaquette is image-only). One building, one access on avenue de la Division Leclerc. Nothing to add.

**GA03 Aulnay** (fascicule, Sept. 2026). One building, a through hall open east and west, accesses on its four faces within about 25 m. Nothing to add.

**GA04 Sevran - Beaudottes** (fascicule Sept. 2026, plaquette May 2022). One building east of the RER B, three accesses on it, a "cheminement de correspondance" under the tracks to the RER B. Nothing to add, transfer 180 s plausible. Depth 30 m, as in the model.

**GA05 Sevran - Livry** (fascicule Sept. 2026, plaquette Dec. 2021). Main building south of the tracks (place de la Gare), a second building north of the tracks on rue d'Estienne d'Orves with its own access, the two joined by an underground corridor. Added the north access (OpenStreetMap already maps the new building). The leaflets also show a new bridge over the canal de l'Ourcq for buses, bikes and pedestrians to the forecourt: it is in OpenStreetMap (bridge way 954559684, footways 966153481/483/485), so the walking network has it. Depth 20 m, as in the model.

**GA06 Clichy - Montfermeil** (fascicule Sept. 2026, plaquette Jan. 2022). One building, one access (allée Anatole France side). Tram T4 nearby, not modelled. Depth −24.5 m in the plaquette, 24 m in the model.

**GA07 Chelles** (fascicule Sept. 2026). Building north of the tracks on boulevard Chilpéric, a "couloir de correspondance" west to the existing SNCF station (RER E), and a second corridor under the tracks to an access on the south side, by rue du Chemin de Fer. Added that south access, placed from the plan. Doubt: the plan is rotated about 16° from north and has no scale bar, so I scaled it on the street spacing. The existing south entrance of the RER station (IDFM "av. du Maréchal de Lattre de Tassigny", OSM "Rue de la Paix") is about 100 m further west, so the new access is a different one. Transfer to the RER E 300 s, plausible.

**GA10 Champigny Centre** (plaquette, March 2022). Main building west of the Grande Ceinture viaduct (av. Roger Salengro, rue du Cimetière), a second building east of the viaduct on rue Jean Jaurès with its own access and forecourt (the line 15 Est side). Added the east access. Text: quays "à près de 20 mètres", the model has 21 m.

**GA11 Saint-Maur - Créteil**: already done (lifts first, RER A link), not re-read.

**GA13 Le Vert de Maisons** (plaquette, Feb. 2022). Main building on avenue de la Liberté, a second station building on rue de Naples (Alfortville side) with an access, joined by a corridor under the tracks and the RER D platforms. Added the rue de Naples access, at the west end of the existing RER underpass, which the plan puts at the same place. Depth: 35 m in the text, −36 m on the cross-section, 35 m in the model.

**GA15 Vitry Centre** (plaquette, Feb. 2024, titled Mairie de Vitry-sur-Seine). One building, one access by the T9 stop. Nothing to add. **Depth contradiction**: the leaflet says "les quais de la ligne 15 Sud se situent à 20 mètres de profondeur", the model has 25 m from the SGP station page.

**GA16 Villejuif Louis Aragon** (Dec. 2019). Not a station leaflet: an overview of the two Villejuif stations and a service shaft, no access plan. Not usable.

**GA17 Villejuif Institut Gustave Roussy**: the listed file is the Fort d'Issy - Vanves - Clamart leaflet (Dec. 2021). No leaflet for this station.

**GA18 Arcueil - Cachan** (plaquette, March 2019). The station "se glisse sous les voies du RER B" with "deux accès, de part et d'autre de l'actuelle gare RER": one on place du Marché, one west of the tracks by rue de la Coopérative. On the plan (20 m bar) they are about 70 m apart, so about 35 m each from the station point (between the OSM works sites, 48 m and 69 m). Not added. Text: "Depuis le RER B, 30 m de dénivelé (4 minutes)", the model's transfer is 240 s, a match. IDFM's "marché Carnot" entrance, 48 m from the station point, may already be the new shared hall. Depth 26 m in the text, 25 m in the model.

**GA19 Bagneux** (plaquette, Nov. 2018). One building, two accesses on it, an underground corridor west to the line 4 terminus. Nothing to add, transfer 180 s plausible. Depth 33 m, as in the model.

**GA20 Châtillon - Montrouge** (plaquette, Sept. 2021). One building, one access on avenue de la République, a "passerelle de correspondance" over the tracks to the line 13 platforms. Nothing to add, the model's 240 s transfer covers the footbridge. Depth: 32 m in the text and the model, −30 m on the cross-section.

**GA21 Fort d'Issy - Vanves - Clamart** (plaquette, Aug. 2017, same plan in the Dec. 2021 leaflet listed under GA17). Main building south of the tracks, access on a forecourt facing boulevard des Frères Vigouroux. A second building north of the tracks between rue du Chemin Vert and rue du Clos Montholon, with an access at each end. A "couloir de correspondance" to the Transilien N station (Clamart). The station point lies on the tracks between the two buildings. Added the main south access (90 m). Not added: the north building's accesses, about 40 to 65 m from the station point, which the station-point entrance roughly stands for. **Flag**: the corridor to the Transilien N is not modelled (line N is not in the model).

**GA22 Issy RER** (plaquette, July 2021). One building (avenue de Verdun, rue Aristide Briand), several accesses on it. An underground corridor, 18 m deep under place Léon Blum, from the RER C station to the station's exchange hall, with an "accès souterrain vers le couloir de correspondance" at the RER end. The text says "Depuis le RER C", so I read it as the transfer route, not a street entrance. Not added. The model's 270 s transfer (RER C platform 247 m away) fits. Depth −21.6 m, 22 m in the model.

**GA23 Pont de Sèvres** (plaquette, May 2021): north entrance already added. Re-checked: the "accès quai de la future gare" (a lift at the landing of the footbridge to Île Seguin and the Seine Musicale) is about 35 m west of the station point. The footbridge itself is open (2022) and in OpenStreetMap. Nothing missing.

**GA24 Saint-Cloud** (fascicule, Dec. 2024). Station along rue Dailly, "plusieurs entrées le long de la rue Dailly", and from the upper town "via la nouvelle passerelle reliée à la gare SNCF" over the tracks. **Flag**: the footbridge to the SNCF station (Transilien L and U, not modelled) and the upper-town access through it are not modelled. The plan is too small to place the upper-town end. Depth "près de 50 mètres", 48 m in the model.

**GA25 Rueil - Suresnes Mont-Valérien** (fascicule, Jan. 2025). One building, three accesses (Mail Simone Veil to the west, south, east), at most about 45 m from the building's centre (25 m bar). Not added. Depth 25 m, as in the model.

**GA26 Nanterre La Boule** (fascicule, Dec. 2024). One building, one access (place de la Boule side). Nothing to add. Depth 29 m, as in the model.

**GA27 Nanterre La Folie** (fascicule, June 2025). One building beside the RER E platforms, accesses at its west end. Text: "L'accès aux quais du RER E pourra se faire soit par un passage souterrain directement accessible depuis l'intérieur de la gare, soit par la passerelle surplombant les voies ferrées". Added the `gpe_entrances` row: the station's entrance also leads to the RER E platform. Before this, the RER E's only entrance in the feed was boulevard de la Défense, 146 m south. Depth 27 m, as in the model.

**GA28 La Défense** (fascicule, June 2025). Building on place Louise Bourgeois, an access and an "accès via ascenseur". "Les voyageurs pourront directement rejoindre les quais du RER A en empruntant un passage souterrain." **Not added, needs a change**: IDFM's stop place IDFM:monomodalStopPlace:470549 groups the RER A and the RER E (under the CNIT, a few hundred metres north), so a `gpe_entrances` link would also shorten the way to the RER E. It needs an RER A-only platform id. The model's 150 s transfer stays. Depth 30 m, as in the model.

**GA29 Bécon-les-Bruyères** (fascicule, July 2026). Round building west of rue du Bois de Colombes, joined by a "passerelle (prolongement)" to a footbridge over the tracks to the Transilien L station, with lifts on both sides (place de la Gare north, rue Edgar Quinet and rue Joseph Méry south). **Flag**: the footbridge and the Transilien L link are not modelled. Its north landing (Asnières side, about 100 m or more away) would be a second access to the station, but the plan has no scale and OpenStreetMap does not map it yet.

**GA30 Bois-Colombes** (fascicule, June 2026). Two accesses on the building, within about 20 m. Nothing to add. Transilien J (not modelled) across avenue de Verdun.

**GA31 Les Agnettes** (fascicule, June 2026). Accesses on rue des Bas (west) and rue des Agnettes (east), about 40 m apart (25 m bar). Nothing to add. Line 13 reached by the street, as modelled (270 s).

**GA32 Les Grésillons** (fascicule, July 2026). One access on avenue des Grésillons. Nothing to add.

**GA33 Saint-Denis Pleyel** (plaquette, May 2023). One building, accesses on three faces, a "franchissement urbain" (bridge over the tracks) east to the RER D Stade de France - Saint-Denis station. Nothing to add. The model's 480 s transfer to the RER D covers the bridge. Depth 28 m, as in the model.

**GA34 La Courneuve Six Routes** (plaquette, April 2020). One building, two accesses, a corridor to the T1 stop (trams not modelled). Nothing to add.

**GA35 Le Bourget Aéroport** (plaquette, Sept. 2019). One building, accesses on three faces, a long underground part under avenue du 8 mai 1945. Nothing to add. Depth −20 m, as in the model.

**GA37 Parc des Expositions** (fascicule, Feb. 2025). An aerial station: "l'accès à la gare s'effectuera via trois parvis situés au nord, au sud et à l'ouest où une passerelle permettra une liaison directe avec la gare du RER B". Added the west access, at the landing of the footbridge by the RER B station. **Not placed**: the east footbridge toward the exhibition halls (its access arrow at the south-east) and the north forecourt, because the plan has no scale bar and OpenStreetMap maps neither. **Flag**: the SGP 150 s transfer to the RER B looks short for a 150 to 200 m footbridge plus a 14 m climb.

**GA48 Massy Opéra** (document, Dec. 2025). One building, one access on a new forecourt. Nothing to add. Depth "plus de 20 mètres", 20.1 m in the model.

**GA49 Massy - Palaiseau** (document, Oct. 2025). The station lies in the middle of the 400 m wide track bundle, between the "passerelle le Lien" and the historic footbridge, and is reached from le Lien, whose two ends carry the plan's access arrows. Added both ends (Vilmorin side and Atlantis side). **Needs a change**: the station-point entrance (GPE:GA49:E) is 66 m from le Lien, among the tracks, where no street reaches. It should be dropped for this station, and the table has no way to say so (see "What the tables can't express"). OpenStreetMap already maps new stairs and escalators (construction) up to le Lien at about 110 m north of the station point.

**GA50 Palaiseau / GA51 Orsay - Gif / GA52 CEA Saint-Aubin** (booklet of the three aerial stations Polytechnique, Université Paris-Saclay and Christ de Saclay, June 2025). Polytechnique: one building, accesses on its faces. Université Paris-Saclay: accesses at both ends of a building about 100 m long, so about 50 m each from its centre. Christ de Saclay: no access arrow readable. Nothing added.

**GA56 Versailles Chantiers** (plaquette, May 2024). Building south of the existing station, its access on the rue de la Porte de Buc forecourt, and a direct link into the existing footbridge over the tracks: "reliée à la gare SNCF Versailles Chantiers existante par une passerelle, promenade de 2 minutes". The works include a "nouvel accès voyageurs rue de la Porte de Buc, suivie de la démolition de l'accès existant". Nothing added: the station point already stands for the Porte de Buc access, and IDFM's "r. de la porte de buc" entrance is 76 m away. **Flag**: the model's 390 s transfer to the RER C looks long next to "2 minutes" plus 21 m. Transilien N and U (not modelled) are reached the same way. Depth 21 m, as in the model.

**GA64 Stade de France** (fascicules Nov. 2026 and Sept. 2024). A low building "dans le prolongement de la gare du RER B", main access to the west "facilitera les correspondances avec le RER B", a second access to the east, about 35 m apart. Nothing added. **Flag**: the model has no transfer listed for this station (the transfer is by the street between the entrances, 66 to 90 m). That is plausible here, but note that the L15 Est stations GA64 to GA74 have no SGP transfer at all.

**GA65 Mairie d'Aubervilliers** (fascicule, Feb. 2025). One building, two accesses about 25 m apart, line 12 terminus reached by the street. Nothing to add.

**GA66 Fort d'Aubervilliers** (fascicule, Jan. 2025). "deux vastes entrées avec parvis", one at each end of the building, about 25 m from its centre (20 m bar). Line 7 by the street. Nothing to add.

**GA68 Bobigny Pablo Picasso** (fascicule July 2024, the Jan. 2025 document is a generic line 15 booklet). Two station buildings at the two ends of a 120 m station box (it matches the OSM works site), each with an access, so about 55 m from the station point, at the threshold. Not added. **Flag**: "En correspondance directe avec la ligne 5 du métro", but the model has no in-station transfer (by the street, the line 5 platforms are 59 to 67 m away).

**GA69 Pont de Bondy** (fascicule April 2025, works leaflet March 2026). A loop-shaped station on the south bank of the canal de l'Ourcq. A footbridge over the canal to an access on the Bobigny side (north), a branch under the N186 bridges to an access on the Bondy side (east), and two accesses close to the station (forecourt on the Noisy-le-Sec side, T1). "deux passerelles piétonnes, assurant un accès depuis les deux rives du canal". Added the north and east accesses. Doubt: positions from the plan (20 m bar), which sits about 20 to 30 m off the OSM features, ±20 m. **Flag**: the footbridge is also a new pedestrian crossing of the canal, which OpenStreetMap does not have yet. The model only crosses there through the station.

## Stations with no usable document

- No document found: GA08 Noisy - Champs, GA09 Bry - Villiers - Champigny, GA12 Créteil L'Echat, GA14 Les Ardoines, GA36 Triangle de Gonesse, GA40 Le Mesnil-Amelot, GA46 Aéroport d'Orly, GA47 Antonypôle, GA53 Saint-Quentin Est, GA55 Satory, GA67 Drancy - Bobigny, GA70 Bondy, GA71 Rosny Bois-Perrier, GA73 Val de Fontenay, GA74 Nogent - Le Perreux.
- Document not usable: GA16 Villejuif Louis Aragon (overview, no access plan), GA17 Villejuif Institut Gustave Roussy (the file is the Fort d'Issy - Vanves - Clamart leaflet), GA38 Aéroport Charles de Gaulle T2 (line 17 newsletter of July 2023, nothing on the station's access).

## What the tables can't express (no code changed)

1. **Dropping or moving the station-point entrance.** At Massy - Palaiseau, the station point is among the tracks, and Fort d'Issy - Vanves - Clamart's is on the tracks too. `build_feed` always creates `GPE:<code>:E` at the station point. A column such as `replaces_station_point` in `gpe_extra_entrances.csv`, or a separate override table, would let a leaflet entrance replace it.
2. **A link to one line of a multi-line IDFM stop place.** At La Défense, the GPE passage leads to the RER A, but IDFM:monomodalStopPlace:470549 groups the A and the E. `gpe_entrances.csv` needs a stop id that holds the RER A alone, or a line filter.
3. **Lines not in the model.** The corridors and footbridges to the Transilien N (Fort d'Issy - Vanves - Clamart, Versailles Chantiers), L (Bécon-les-Bruyères, Saint-Cloud), J (Bois-Colombes) and U (Saint-Cloud, Versailles Chantiers) can't be represented.
4. **Page wording.** On a GPE station page, the map's legend says "Positions : ... accès d'Île-de-France Mobilités pour les accès ajoutés", but the added GPE entrances come from SGP plans and OpenStreetMap. On GPE-only stations it also counts "1 accès placé au quai, faute d'accès connu" while the map shows only the added entrances. The text predates this change (Pont de Sèvres shows the same).

## Totals

- 59 GPE stations. 41 have a usable plan (49 documents listed, plus the Palaiseau booklet covering Orsay - Gif and CEA Saint-Aubin). 3 have only an unusable document, 15 have none.
- Added: 10 entrances to `gpe_extra_entrances.csv` at 8 stations (Sevran - Livry, Chelles, Champigny Centre, Le Vert de Maisons, Fort d'Issy - Vanves - Clamart, Parc des Expositions, Massy - Palaiseau ×2, Pont de Bondy ×2), and 1 link to `gpe_entrances.csv` (Nanterre La Folie to the RER E). Positions: 5 from OpenStreetMap (or IDFM), 5 placed from the plan against OSM streets (±20 m).
- Flagged without modelling: 12 pedestrian connections or transfers (Fort d'Issy - Vanves - Clamart to the Transilien N, Saint-Cloud and Bécon-les-Bruyères footbridges to the Transilien, Versailles Chantiers transfer time, Parc des Expositions east footbridge, north forecourt and transfer time, La Défense to the RER A, Massy - Palaiseau station point, Bobigny to line 5, Stade de France transfer, the Pont de Bondy canal crossing, Arcueil - Cachan's possible shared hall with the RER B).
- Depth contradictions: Vitry Centre (leaflet 20 m, model 25 m), small ones at Châtillon - Montrouge (cross-section −30 m, model 32 m), Le Vert de Maisons (−36 m, model 35 m), Arcueil - Cachan (26 m, model 25 m). Openings: none that contradict the model (the older line 15 Sud leaflets still say "fin 2025", the model opens it end 2027).
