# What changes on the network by the end of 2027

Collated on 24 December 2026 for ticket #74. Research only: no scenario was built and scenarios.py was not touched.
`changes.csv` has one row per change with its source, its date and an exact quote. `other_sources.csv` has the other
statements on the same change. `scripts/network_changes.py check` looks for every quote on its page again.

## Summary

Announced with a day, for passengers:

- **RER E to Mantes-la-Jolie, 28 February 2027**: ten stations west of Nanterre-La-Folie, 3 trains an hour. The line J
  trains to Mantes via Poissy stop the same day. The off-peak trains from Vernon become direct after Mantes, probably the
  same day too (my inference, IDFM gives no day).
- **CDG Express, 28 March 2027**: Gare de l'Est to the airport in 20 minutes, every 15 minutes, with its own fare.

Announced for the last months of the year, so at risk:

- **Line 15 South**: autumn 2027 for its builder, "fin d'année 2027" for IDFM.
- **Line 18 to Orly**: "fin 2027" for its builder. IDFM's release on the year 2027 does not mention this section.

Line 18's first section, Massy-Palaiseau to Christ de Saclay, was due in December 2026. It is now due in early 2027.

**No metro line other than the Grand Paris Express is extended by the end of 2027**, and no RER other than the E. No
tramway or T Zen opens in 2027 for certain: T Zen 5 is announced for early 2028, or between the end of 2027 and early
2028. The T13, the T1 east, the T Zen 2 and 3 and the Bus EVE are all later. No line or station was found closing for
good, apart from the line J trains that the RER E replaces.

The timetable changes of December 2026 that were checked are already in the feed the map uses. None of the openings of
2027 is.

## A. By the end of 2027

"By end 2027" and "Confidence" are my reading. The reason for each, in the source's terms, is in `changes.csv`.
"In the feed" is IDFM's GTFS file downloaded on 22 December 2026, which ends on 20 January 2027.

<!-- table coming -->
|  | Line | Change | Date as published | By end 2027 | Confidence | In the feed | 22 Dec. release | Source |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| A01 | RER E | Extension west to Mantes-la-Jolie over the line J tracks via Poissy | 2027-02-28 | yes | firm | no | yes | [Île-de-France Mobilités, 2026-12-10](https://presse.iledefrance-mobilites.fr/ile-de-france-mobilites-ajoute-des-rer-et-des-trains-sur-10-de-ses-lignes/?lang=fr) |
| A02 | Transilien J | The Paris Saint-Lazare - Mantes via Poissy trains (J5) end, taken over by the RER E | 2027-02-28 | yes | firm | no | no | [rer-eole.fr, undated](https://www.rer-eole.fr/faq/) |
| A03 | Transilien J | Off-peak trains from Vernon run direct between Mantes-la-Jolie and Paris | service annuel 2027, no day given | yes | likely | no | no | [Île-de-France Mobilités, 2026-12-10](https://presse.iledefrance-mobilites.fr/ile-de-france-mobilites-ajoute-des-rer-et-des-trains-sur-10-de-ses-lignes/?lang=fr) |
| A04 | CDG Express | New direct line to the airport | 2027-03-28 | yes | firm | no | no | [CDG Express, undated](https://cdgexpress.com/) |
| A05 | Metro 18 | First section | early 2027 (début 2027) | yes | likely | no | yes | [Société des grands projets, 2026 (site footer)](https://www.grandparisexpress.fr/ligne-18) |
| A06 | Metro 18 | Extension east to Orly | end of 2027 (fin 2027) | at risk | at risk | no | no | [Société des grands projets, 2026 (site footer)](https://www.grandparisexpress.fr/ligne-18) |
| A07 | Metro 15 South | New line | end of 2027 (IDFM), autumn 2027 (Société des grands projets) | at risk | at risk | no | yes | [Île-de-France Mobilités, 2026-12-22](https://presse.iledefrance-mobilites.fr/2027-une-nouvelle-annee-de-transformation-pour-les-transports-franciliens/?lang=fr) |
| A08 | Transilien N | Faster trains on the Mantes - Paris-Montparnasse axis | March 2027 | yes | likely | no | no | [Transilien SNCF Voyageurs, 2026-11-30](https://meslignesnetu.transilien.com/2026/11/30/a-partir-du-13-decembre-une-nouvelle-offre-ferroviaire-sur-les-lignes-n-u/) |
| A09 | Transilien J | 18 trains a day put back between Paris Saint-Lazare and Les Mureaux | 2027-01-04 | yes | firm | yes | no | [Île-de-France Mobilités, 2026-12-23](https://presse.iledefrance-mobilites.fr/ligne-j-8-rames-supplementaires-et-18-circulations-retablies-des-ce-lundi-4-janvier/?lang=fr) |
| A10 | T Zen 5 | New bus rapid transit line | early 2028, or between the end of 2027 and early 2028 | at risk | at risk | no | no | [Ville de Vitry-sur-Seine, 2026 (undated, works begun "cet été")](https://www.vitry94.fr/le-tzen-5-mis-en-circulation-debut-2028/) |
| A11 | Bus 391 | Extension to Institut Gustave-Roussy | autumn 2027 | at risk | at risk | no | no | [Ville de Cachan, 2026-11-25, updated 2026-11-26](https://ville-cachan.fr/actualites/ile-de-france-mobilites-fait-evoluer-ses-lignes-ce-qui-change-a-cachan/) |
| A12 | Bus 162 | New route through Cachan, two new stops | 2027 | yes | likely | no | no | [Ville de Cachan, 2026-11-25, updated 2026-11-26](https://ville-cachan.fr/actualites/ile-de-france-mobilites-fait-evoluer-ses-lignes-ce-qui-change-a-cachan/) |
| A13 | Express A14 (Rosny) | New express coach line | 2027, about when the RER E opens | yes | at risk | no | no | [La Gazette en Yvelines / Temps Réel 78, 2026-01-07](https://lagazette-yvelines.fr/2026/01/07/une-nouvelle-ligne-de-bus-vers-la-defense-en-2027/) |
| A14 | Express A14 (Limay) | The express coach to La Défense starts from Limay instead of Mantes-la-Jolie | 2027 or 2030, not settled | unknown | at risk | no | no | [Temps Réel 78, 2026-01-01](https://tr78.fr/2026/01/01/la-ligne-a14-express-partira-de-limay-pour-rejoindre-la-defense/) |
| A15 | Bus 4401, 4409, 4437, 4441, 4456, 4458, 4461, 4462, 9103 | Adjusted timetables, and the order of two stops in Dourdan on 4456 (and 4458, by the look of it) | 2027-01-04 | yes | firm | yes | no | [Île-de-France Mobilités, undated, page not read](https://www.iledefrance-mobilites.fr/actualites/locales/detail/evolution-lignes-essonne-sud-ouest-janvier-2027) |
| A16 | Essonne Sud Ouest network | Second step of the same adjustments | after the school holidays of February 2027 | yes | likely | no | no | [Île-de-France Mobilités, undated, page not read](https://www.iledefrance-mobilites.fr/actualites/locales/detail/evolution-lignes-essonne-sud-ouest-janvier-2027) |
<!-- end coming -->

### Already running

These started before the end of 2026. They are listed because IDFM's releases present them as the 2027 service.

<!-- table running -->
|  | Line | Change | Since | In the feed | What the feed shows | Source |
| --- | --- | --- | --- | --- | --- | --- |
| A20 | RER C | Earlier first train | 2026-12-13 or 14 | yes | 04:41 and 05:25 are in the feed for 2027-01-05. | [Île-de-France Mobilités, 2026-12-10](https://presse.iledefrance-mobilites.fr/ile-de-france-mobilites-ajoute-des-rer-et-des-trains-sur-10-de-ses-lignes/?lang=fr) |
| A21 | RER D | 3 more direct trains Paris - Malesherbes | 2026-12-13 or 14 | yes | 06:24, 09:54 and 08:18 are in the feed for 2027-01-05. | [Île-de-France Mobilités, 2026-12-10](https://presse.iledefrance-mobilites.fr/ile-de-france-mobilites-ajoute-des-rer-et-des-trains-sur-10-de-ses-lignes/?lang=fr) |
| A22 | Transilien H | 30 more stops a day at Deuil-Montmagny | 2026-12-13 or 14 | yes | 169 stops on 2027-01-05, 12 an hour at peaks against 8 off-peak. No earlier feed at hand to compare with. | [Île-de-France Mobilités, 2026-12-10](https://presse.iledefrance-mobilites.fr/ile-de-france-mobilites-ajoute-des-rer-et-des-trains-sur-10-de-ses-lignes/?lang=fr) |
| A23 | Transilien L | Late trains added or extended | 2026-12-13 or 14 | not checked | Line L was not read. | [Île-de-France Mobilités, 2026-12-10](https://presse.iledefrance-mobilites.fr/ile-de-france-mobilites-ajoute-des-rer-et-des-trains-sur-10-de-ses-lignes/?lang=fr) |
| A24 | Transilien N | More stops at Villepreux-Les Clayes, Fontenay-le-Fleury and Saint-Cyr | 2026-12-13 or 14 | yes | 133 stops at Villepreux and at Fontenay, 198 at Saint-Cyr on 2027-01-05. No earlier feed at hand to compare with. | [Île-de-France Mobilités, 2026-12-10](https://presse.iledefrance-mobilites.fr/ile-de-france-mobilites-ajoute-des-rer-et-des-trains-sur-10-de-ses-lignes/?lang=fr) |
| A25 | Transilien P | 1 more train from Coulommiers | 2026-12-13 or 14 | yes | 18:31 is in the feed for 2027-01-05. | [Île-de-France Mobilités, 2026-12-10](https://presse.iledefrance-mobilites.fr/ile-de-france-mobilites-ajoute-des-rer-et-des-trains-sur-10-de-ses-lignes/?lang=fr) |
| A26 | Transilien U | 2 more evening trains | 2026-12-13 or 14 | not checked |  | [Île-de-France Mobilités, 2026-12-10](https://presse.iledefrance-mobilites.fr/ile-de-france-mobilites-ajoute-des-rer-et-des-trains-sur-10-de-ses-lignes/?lang=fr) |
| A27 | TER Centre-Val de Loire and others | 7 more TER stops a weekday | 2026-12-13 or 14 | not checked |  | [Île-de-France Mobilités, 2026-12-10](https://presse.iledefrance-mobilites.fr/ile-de-france-mobilites-ajoute-des-rer-et-des-trains-sur-10-de-ses-lignes/?lang=fr) |
| A28 | Bus, Bords de Marne and Boucle Nord de Seine | Two restructurings: over 20 lines (new 314) and about 12 lines | 2026-11-01 | yes | Route 314 is there (Neuilly-Plaisance RER). The others were not compared. | [Île-de-France Mobilités, 2026-10-21](https://presse.iledefrance-mobilites.fr/ile-de-france-mobilites-restructure-et-reorganise-loffre-de-bus-sur-les-territoires-des-bords-de-marne-et-de-boucle-nord-de-seine/?lang=fr) |
| A29 | T Zen 4 | Opened | 2026-02-10 | yes | Route Tzen4, 237 trips on 2027-01-05. | [Île-de-France Mobilités, 2026-12-22](https://presse.iledefrance-mobilites.fr/2027-une-nouvelle-annee-de-transformation-pour-les-transports-franciliens/?lang=fr) |
<!-- end running -->

### Which ones change journeys the most

A judgement, not a measure:

1. Line 15 South, if it opens: 16 stations and a first ring link between lines that only meet in Paris today.
2. The RER E to Mantes: direct trains from the Seine valley to La Défense, where a change is needed today. The gain is in
   the change avoided more than in frequency: the project's site gives 3 trains an hour today at peaks and 2 off-peak.
3. Line 18 to Orly, for the Saclay plateau. The first section alone does less.
4. The direct trains from Vernon, for Mantes off-peak: more than 20 minutes, says IDFM.
5. The CDG Express, only if the map ignores its fare.

## The calendar in scenarios.py

| Section | scenarios.py | Latest official date | Match |
| --- | --- | --- | --- |
| Line 18, Massy-Palaiseau to Christ de Saclay | 2026 | Early 2027 (SGP), "prochaine" (IDFM, 22 December 2026) | **No** |
| Line 18, Massy-Palaiseau to Orly | 2027 | End of 2027 (SGP) | Yes, at risk |
| Line 15 South | 2027 | Autumn 2027 (SGP), end of 2027 (IDFM) | Yes, at risk |
| Line 16 | 2028, 2029 | 2028, 2029 | Yes |
| Line 17 | 2028, 2029, 2030 | 2028, 2029, 2030 | Yes |
| Line 18, to Versailles-Chantiers | 2030 | 2030 | Yes |
| Line 15 West and East | 2031 | 2031 | Yes |

Only the text at the top of scenarios.py is out of date. The networks are not: the first one is the end of 2027, and
both sections of line 18 are still announced by then. If line 15 South or line 18 to Orly slips by a few months, the 2027
network describes a date that has not come yet.

At Villiers-Champigny-Bry, the station for the RER E and line P is due in 2030. Until then line 15 has no train there.

## IDFM's release on 2027, item by item

"2027, une nouvelle année de transformation pour les transports franciliens", 22 December 2026. Rows taken from it:
A01 (RER E), A05 (line 18), A07 (line 15 South), A21, A22 and A24 (RER D, lines H and N), A29 (T Zen 4).

Left out, and why:

- New and renovated trains (MF19 on lines 3bis, 10 and 13, MP14, M18, RER NG, Z2N, MI2N, Regio2N, Francilien, AGC): the
  release gives no run time and no frequency that changes.
- 1,245 buses and nine depots converted, among them Choisy-le-Roi for the T Zen 5: no line changes, no opening date.
- Plan Bus 2: "orientations et décisions" expected in 2027, no line named.
- Seven new lines of planned car sharing ("covoiturage planifié"): not public transport with a timetable.
- Tickets, bank cards, bicycle stations, car parks, station works: no change to the network.

Where it differs from other pages:

- Line 18: the release says "une mise en service prochaine". Press articles of 23 December quote the same
  sentence with "au premier trimestre 2027". The page may have been edited, I can't tell which wording came first.
- Line 18 to Orly: not mentioned, where the SGP's page says "fin 2027".
- Line 15 South: "fin d'année 2027", where the SGP says "automne 2027".
- It does not mention the CDG Express, which IDFM's works release of 25 November puts in March.

## Announced around 2027 once, now later

<!-- table later -->
|  | Line | Change | From, to | Date as published | Status | Source |
| --- | --- | --- | --- | --- | --- | --- |
| L01 | T13 | Phase 2 | Lisière-Pereire (Saint-Germain-en-Laye) to Poissy and Achères-Ville, 4 new stations, about 10 km | during 2028 | under construction | [État, 2025-06-16](https://www.drieat.ile-de-france.developpement-durable.gouv.fr/IMG/docx/20250616_-_cp_lancement_des_travaux_t13_2_.docx) |
| L02 | T1 east | Extension, first to Rue de Rosny, then to Val de Fontenay | Noisy-le-Sec to Val de Fontenay | 2030 or 2031 for the infrastructure, 2028 for the part to Rue de Rosny | under construction | [TED, Official Journal of the European Union, 2026-04](https://ted.europa.eu/en/notice/244963-2026/pdf) |
| L03 | T Zen 2 | New bus rapid transit line | Lieusaint (Carré Sénart) to Melun | by 2031 | under construction | [Département de Seine-et-Marne, 2026](https://www.seine-et-marne.fr/fr/actualites/travaux-tzen-2-se-poursuivent-dans-melun) |
| L04 | T Zen 3 | New bus rapid transit line | Porte de Pantin to Les Pavillons-sous-Bois (Gargan) | about 2030 | studies, before works | [Département de la Seine-Saint-Denis, 2025-05](https://tzen3.fr/files/280-tzen-3-16-pages-bd_1aa28fe71a6784b7ee4752a24172ef97.pdf) |
| L05 | Bus EVE | New busway | Esbly to Val d'Europe | about 2032 | studies | [Île-de-France Mobilités, on the site of the city of Esbly, 2026-09](https://www.esbly.fr/wp-content/uploads/2026/09/Lettre-dinformation-BUS-EVE.pdf) |
| L06 | RER E and line P | New station Villiers - Champigny - Bry, interchange with line 15 South | Villiers-Champigny-Bry | 2030 | under construction | [Département du Val-de-Marne, undated](https://www.valdemarne.fr/le-conseil-departemental/cadre-de-vie/ameliorer-les-deplacements/gare-villiers-champigny-bry-vcb-un-nouveau-pole-multimodal-pour-lest-francilien) |
| L07 | Roissy-Picardie | New railway, regional and high-speed trains | Roissy CDG 2 TGV to the Paris - Creil line at Survilliers-Fosses | end of 2028 | under construction | [Construction BTP, 2026-07-06](https://www.constructionbtp.com/rail/article/2026/07/06/155757/roissypicardie-bientot-fin-des-chantiers-les-plus-chers-sncf-reseau-pour-2026) |
| L10 | Metro 16 | First section | Saint-Denis Pleyel to Parc du Blanc-Mesnil | 2028 | under construction | [Société des grands projets, 2026 (site footer)](https://www.grandparisexpress.fr/ligne-16) |
| L11 | Metro 16 | Second section | Parc du Blanc-Mesnil to Noisy-Champs | 2029 | under construction | [Société des grands projets, 2026 (site footer)](https://www.grandparisexpress.fr/ligne-16) |
| L12 | Metro 17 | First section | Saint-Denis Pleyel to Le Bourget Aéroport | 2028 | under construction | [Société des grands projets, 2026 (site footer)](https://www.grandparisexpress.fr/ligne-17) |
| L13 | Metro 17 | Second section | Le Bourget Aéroport to Parc des Expositions | 2029 | under construction | [Société des grands projets, 2026 (site footer)](https://www.grandparisexpress.fr/ligne-17) |
| L14 | Metro 17 | Third section | Parc des Expositions to Le Mesnil-Amelot | 2030 | under construction | [Société des grands projets, 2026 (site footer)](https://www.grandparisexpress.fr/ligne-17) |
| L15 | Metro 18 | Extension west | Christ de Saclay to Versailles-Chantiers | 2030 | under construction | [Société des grands projets, 2026 (site footer)](https://www.grandparisexpress.fr/ligne-18) |
| L16 | Metro 15 West and East | The ring closed | Pont de Sèvres to Saint-Denis Pleyel and Champigny | 2031 | under construction | [Société des grands projets, 2026 (site footer)](https://www.grandparisexpress.fr/ligne-15-sud) |
<!-- end later -->

## B. Metro and RER extensions beyond the Grand Paris Express

None of these is there at the end of 2027. For the metro, no source read says that one is under construction,
declared of public utility or dated by its owner.

The regional plan, the SDRIF-E (adopted on 11 September 2024, approved by decree on 10 June 2025), lists them in annex 3
of its "Orientations réglementaires", printed pages 70 to 72. The list was read as text. It gives a number, a name and a
mode: no date, no station between the ends, no run time, no frequency. The matching map ("Projet d'aménagement régional",
page 142) has no text in the file: it was not read, and nothing here is taken from it.

It has 14 extensions of today's metro lines (B01 to B14), and 4 entries for line 18 or new lines (B15 to B18).

The plan's metro projects are being studied together. In July 2025 the State, the Region and IDFM launched studies of 15
of them, to be ranked at the end of 2027, with a warning: "tous les projets ne pourront être réalisés à l'horizon 2040".
The release doesn't name the 15. Being in it is confirmed here for line 10 (both ends) and line 12 only.

### Metro

<!-- table metro -->
|  | Line | From, to | In the SDRIF-E (no., page) | Date | Status | Source |
| --- | --- | --- | --- | --- | --- | --- |
| B01 | Metro 1 east | Château de Vincennes to Les Rigollots, Grands Pêchers, Val de Fontenay (about 5 km) | 6, p. 70 | about 2040 (press) | new consultation held 5 October to 11 December 2026, no declaration of public utility | [Région Île-de-France, Institut Paris Region, 2025-06-10](https://www.institutparisregion.fr/fileadmin/DataStorage/SavoirFaire/NosTravaux/planification/idf2040/sdrife/fascicules-cartes/okdecret/Sdrif_2025_OR.pdf) |
| B02 | Metro 1 west | La Défense to Nanterre La Boule or La Garenne-Colombes (alternatives) | 53, p. 71 | none | in the regional plan, named for upstream studies in the state-region contract | [Région Île-de-France, Institut Paris Region, 2025-06-10](https://www.institutparisregion.fr/fileadmin/DataStorage/SavoirFaire/NosTravaux/planification/idf2040/sdrife/fascicules-cartes/okdecret/Sdrif_2025_OR.pdf) |
| B03 | Metro 2 west | Porte Dauphine to Rueil - Suresnes Mont-Valérien (line 15 West) | 59, p. 71 | none | in the regional plan, named for upstream studies in the state-region contract | [Région Île-de-France, Institut Paris Region, 2025-06-10](https://www.institutparisregion.fr/fileadmin/DataStorage/SavoirFaire/NosTravaux/planification/idf2040/sdrife/fascicules-cartes/okdecret/Sdrif_2025_OR.pdf) |
| B04 | Metro 3 east | Gallieni to Montreuil | 58, p. 71 | none | in the regional plan, named for upstream studies in the state-region contract | [Région Île-de-France, Institut Paris Region, 2025-06-10](https://www.institutparisregion.fr/fileadmin/DataStorage/SavoirFaire/NosTravaux/planification/idf2040/sdrife/fascicules-cartes/okdecret/Sdrif_2025_OR.pdf) |
| B05 | Metro 3 west | Pont de Levallois to Bécon-les-Bruyères or Les Vallées (alternatives) | 60, p. 71 | none | in the regional plan, named for upstream studies in the state-region contract | [Région Île-de-France, Institut Paris Region, 2025-06-10](https://www.institutparisregion.fr/fileadmin/DataStorage/SavoirFaire/NosTravaux/planification/idf2040/sdrife/fascicules-cartes/okdecret/Sdrif_2025_OR.pdf) |
| B06 | Metro 4 south | Bagneux - Lucie Aubrac to Châtenay-Malabry | 56, p. 71 | none | in the regional plan, named for upstream studies in the state-region contract | [Région Île-de-France, Institut Paris Region, 2025-06-10](https://www.institutparisregion.fr/fileadmin/DataStorage/SavoirFaire/NosTravaux/planification/idf2040/sdrife/fascicules-cartes/okdecret/Sdrif_2025_OR.pdf) |
| B07 | Metro 5 south | Place d'Italie to Place de Rungis | 8, p. 70 | none | in the regional plan, named for upstream studies in the state-region contract | [Région Île-de-France, Institut Paris Region, 2025-06-10](https://www.institutparisregion.fr/fileadmin/DataStorage/SavoirFaire/NosTravaux/planification/idf2040/sdrife/fascicules-cartes/okdecret/Sdrif_2025_OR.pdf) |
| B08 | Metro 7 north | La Courneuve - 8 Mai 1945 to Le Bourget and Mairie de Drancy | 51, p. 71 | none | in the regional plan, named for upstream studies in the state-region contract | [Région Île-de-France, Institut Paris Region, 2025-06-10](https://www.institutparisregion.fr/fileadmin/DataStorage/SavoirFaire/NosTravaux/planification/idf2040/sdrife/fascicules-cartes/okdecret/Sdrif_2025_OR.pdf) |
| B09 | Metro 9 east | Mairie de Montreuil to Montreuil-Hôpital | 52, p. 71 | none | in the regional plan, named for upstream studies in the state-region contract | [Région Île-de-France, Institut Paris Region, 2025-06-10](https://www.institutparisregion.fr/fileadmin/DataStorage/SavoirFaire/NosTravaux/planification/idf2040/sdrife/fascicules-cartes/okdecret/Sdrif_2025_OR.pdf) |
| B10 | Metro 10 east | Gare d'Austerlitz to Ivry (Place Gambetta), then Les Ardoines | 48, p. 71 | about 2040 for the first phase (an association) | studies, nine routes shown to local councils in September 2026 | [Région Île-de-France, Institut Paris Region, 2025-06-10](https://www.institutparisregion.fr/fileadmin/DataStorage/SavoirFaire/NosTravaux/planification/idf2040/sdrife/fascicules-cartes/okdecret/Sdrif_2025_OR.pdf) |
| B11 | Metro 10 west | Boulogne - Pont de Saint-Cloud to Saint-Cloud | 7, p. 70 | none | in the regional plan, named for upstream studies in the state-region contract | [Région Île-de-France, Institut Paris Region, 2025-06-10](https://www.institutparisregion.fr/fileadmin/DataStorage/SavoirFaire/NosTravaux/planification/idf2040/sdrife/fascicules-cartes/okdecret/Sdrif_2025_OR.pdf) |
| B12 | Metro 11 east | Rosny-Bois-Perrier to Noisy-Champs | 49, p. 71 | none | in the regional plan, named for upstream studies in the state-region contract | [Région Île-de-France, Institut Paris Region, 2025-06-10](https://www.institutparisregion.fr/fileadmin/DataStorage/SavoirFaire/NosTravaux/planification/idf2040/sdrife/fascicules-cartes/okdecret/Sdrif_2025_OR.pdf) |
| B13 | Metro 12 south | Mairie d'Issy to Issy RER and Sèvres | 50, p. 71 | none | in the regional plan, named for upstream studies in the state-region contract | [Région Île-de-France, Institut Paris Region, 2025-06-10](https://www.institutparisregion.fr/fileadmin/DataStorage/SavoirFaire/NosTravaux/planification/idf2040/sdrife/fascicules-cartes/okdecret/Sdrif_2025_OR.pdf) |
| B14 | Metro 14 south | Aéroport d'Orly to Morangis | 54, p. 71 | none | asked for locally, reserved works done | [Région Île-de-France, Institut Paris Region, 2025-06-10](https://www.institutparisregion.fr/fileadmin/DataStorage/SavoirFaire/NosTravaux/planification/idf2040/sdrife/fascicules-cartes/okdecret/Sdrif_2025_OR.pdf) |
| B15 | Metro 18 north | Versailles-Chantiers to Nanterre-La-Folie | 43, p. 71 | none | in the regional plan | [Région Île-de-France, Institut Paris Region, 2025-06-10](https://www.institutparisregion.fr/fileadmin/DataStorage/SavoirFaire/NosTravaux/planification/idf2040/sdrife/fascicules-cartes/okdecret/Sdrif_2025_OR.pdf) |
| B16 | New link Nanterre - Pleyel | Nanterre-La-Folie to Saint-Denis Pleyel | 44, p. 71 | none | in the regional plan | [Région Île-de-France, Institut Paris Region, 2025-06-10](https://www.institutparisregion.fr/fileadmin/DataStorage/SavoirFaire/NosTravaux/planification/idf2040/sdrife/fascicules-cartes/okdecret/Sdrif_2025_OR.pdf) |
| B17 | Metro 18 east | Aéroport d'Orly to Montgeron-Crosne and Boissy-Saint-Léger | 57, p. 71 | none | in the regional plan | [Région Île-de-France, Institut Paris Region, 2025-06-10](https://www.institutparisregion.fr/fileadmin/DataStorage/SavoirFaire/NosTravaux/planification/idf2040/sdrife/fascicules-cartes/okdecret/Sdrif_2025_OR.pdf) |
| B18 | Metro 19 | Nanterre-La-Folie to Triangle de Gonesse | 66, p. 72 | none | in the regional plan | [Région Île-de-France, Institut Paris Region, 2025-06-10](https://www.institutparisregion.fr/fileadmin/DataStorage/SavoirFaire/NosTravaux/planification/idf2040/sdrife/fascicules-cartes/okdecret/Sdrif_2025_OR.pdf) |
| B20 | Metro 5 north | Bobigny to Mairie de Drancy | not listed | none | idea | [Wikipedia, 2026-12-13](https://fr.wikipedia.org/wiki/Liste_des_projets_du_m%C3%A9tro_de_Paris) |
| B21 | Metro 13 north | Asnières branch to Port de Gennevilliers or Argenteuil, Saint-Denis branch to Stains - La Cerisaie | not listed | none | idea | [Wikipedia, 2026-12-13](https://fr.wikipedia.org/wiki/Liste_des_projets_du_m%C3%A9tro_de_Paris) |
| B22 | Metro 12 north | Mairie d'Aubervilliers to La Courneuve - Six Routes | not listed | none | idea | [Wikipedia, 2026-12-13](https://fr.wikipedia.org/wiki/Liste_des_projets_du_m%C3%A9tro_de_Paris) |
| B23 | Metro 4 north, metro 9 west | To Mairie de Saint-Ouen, and a loop by Île Seguin | not listed | none | idea | [Wikipedia, 2026-12-13](https://fr.wikipedia.org/wiki/Liste_des_projets_du_m%C3%A9tro_de_Paris) |
<!-- end metro -->

Against the Wikipedia list (read as a check, secondary):

- Lines 2 west and 3 west are in the approved plan, not only in the drafts as the page says.
- Line 1 west is in the plan and not on the page.
- Lines 13 (both branches), 5 north, 12 north, 4 north and 9 west are on the page and not in the plan.
- Stations between the ends are in Wikipedia for lines 3 east, 4, 7, 9, 10, 11 and 12. A primary source was found for
  line 1 east only. They are in the notes of `changes.csv`, to be checked before any use.

### RER and railways

<!-- table rail -->
|  | Line | Change | In the SDRIF-E (no., page) | Date | Status | Source |
| --- | --- | --- | --- | --- | --- | --- |
| R01 | RER E | Full service after the 2027 opening |  | end of 2029 to early 2030 | works to come | [Ville de Mantes-la-Jolie, 2026-06-05](https://www.manteslajolie.fr/information/fil-infos/le-rer-e-arrivera-a-mantes-la-jolie-le-28-fevrier-2027-une-attente-de-pres-de-40-ans-enfin-recompensee-2026-6963/pdf) |
| R02 | RER E east | More trains between Villiers-sur-Marne and Roissy-en-Brie | 40, p. 71 | none found | in the regional plan | [Région Île-de-France, Institut Paris Region, 2025-06-10](https://www.institutparisregion.fr/fileadmin/DataStorage/SavoirFaire/NosTravaux/planification/idf2040/sdrife/fascicules-cartes/okdecret/Sdrif_2025_OR.pdf) |
| R03 | RER C south | The Dourdan and Étampes branches become a line of their own | PAR p. 140 (text, not in the list) | about 2032 (press) | planned | [Région Île-de-France, Institut Paris Region, 2025-06-10](https://www.institutparisregion.fr/fileadmin/DataStorage/SavoirFaire/NosTravaux/planification/idf2040/sdrife/fascicules-cartes/okdecret/Sdrif_2025_PAR.pdf) |
| R04 | RER C / T12 | New station Massy-Pileu | 71, p. 72 | none found | in the regional plan | [Région Île-de-France, Institut Paris Region, 2025-06-10](https://www.institutparisregion.fr/fileadmin/DataStorage/SavoirFaire/NosTravaux/planification/idf2040/sdrife/fascicules-cartes/okdecret/Sdrif_2025_OR.pdf) |
| R05 | Massy - Valenton | Railway upgraded | 45, p. 71 | none found | in the regional plan | [Région Île-de-France, Institut Paris Region, 2025-06-10](https://www.institutparisregion.fr/fileadmin/DataStorage/SavoirFaire/NosTravaux/planification/idf2040/sdrife/fascicules-cartes/okdecret/Sdrif_2025_OR.pdf) |
| R06 | Transilien H | Station at Saint-Denis Pleyel | 68, p. 72 | none found | in the regional plan | [Région Île-de-France, Institut Paris Region, 2025-06-10](https://www.institutparisregion.fr/fileadmin/DataStorage/SavoirFaire/NosTravaux/planification/idf2040/sdrife/fascicules-cartes/okdecret/Sdrif_2025_OR.pdf) |
| R07 | Transilien P | Electrification | 41, p. 71 | none found | in the regional plan | [Région Île-de-France, Institut Paris Region, 2025-06-10](https://www.institutparisregion.fr/fileadmin/DataStorage/SavoirFaire/NosTravaux/planification/idf2040/sdrife/fascicules-cartes/okdecret/Sdrif_2025_OR.pdf) |
| R08 | Paris - Normandy | New railway | 74, p. 72 | none found | in the regional plan | [Région Île-de-France, Institut Paris Region, 2025-06-10](https://www.institutparisregion.fr/fileadmin/DataStorage/SavoirFaire/NosTravaux/planification/idf2040/sdrife/fascicules-cartes/okdecret/Sdrif_2025_OR.pdf) |
| R09 | High-speed trains | New station Aéroport d'Orly - Pont de Rungis | 70, p. 72 | none found | in the regional plan | [Région Île-de-France, Institut Paris Region, 2025-06-10](https://www.institutparisregion.fr/fileadmin/DataStorage/SavoirFaire/NosTravaux/planification/idf2040/sdrife/fascicules-cartes/okdecret/Sdrif_2025_OR.pdf) |
<!-- end rail -->

## Disagreements

| Subject | One source | Another | Newer |
| --- | --- | --- | --- |
| RER E, trains an hour to Mantes at the opening | 4 (city of Mantes, June 2026) | 3 (IDFM, 10 December 2026) | IDFM |
| RER E, full service | end of 2029 or early 2030 (city) | 2029 for the département, 2030 for IDFM (press) | unclear |
| Line 18, first section | from 30 November 2026 (SGP, June) | early 2027 (SGP's page), "prochaine" (IDFM, December) | early 2027 |
| Line 18, first section | 2026 (SGP's progress map, September) | early 2027 (SGP's line 18 page) | early 2027 |
| Line 15 South | autumn 2027 (SGP) | end of 2027 (IDFM, 22 December) | IDFM |
| T Zen 5 | early 2028 (city of Vitry) | between end 2027 and early 2028 (press, from IDFM) | the second, by its date |
| T Zen 2 | 2029 (consultancy, 2024) | 2031 (département, 2026) | 2031 |
| T1 east, to Rue de Rosny | mid-2028 (RATP) | end of 2028 (line committee, June 2026) | end of 2028, both seen as extracts |
| Bus EVE | 2027 (2021 plan) | 2032 (IDFM, September 2026) | 2032 |
| Roissy-Picardie | end of 2027 (Hauts-de-France Mobilités) | end of 2028 (trade press, July 2026) | end of 2028 |
| Line 12 south, terminus | Meudon (state-region contract) | Sèvres (SDRIF-E, study programme) | Sèvres |

## Not found, or not readable

- **iledefrance-mobilites.fr** answers 403 to scripts and to the reading tool. So the RER E project page given for this
  list was not read, nor the pages of lines 18, T1, T13 and T Zen, nor the line committees' documents. The second run of
  the check was let in for two pages (it only looks for the quotes and keeps nothing), then the site refused again. It was
  not tried further, and no copy or archive was used to get round it. The page has to be read in a browser. The press site
  (presse.iledefrance-mobilites.fr) is open and was read.
- ratp.fr, sncf-reseau.com, deplacementspros.com and mesinfos.fr also answer 403.
- Rows marked "search extract" in `read_as` (A15, A16 and one statement on L02) are known from a search engine only. The
  check found the title quoted for A15 on its page.
- The bus lines around line 15 South: IDFM speaks of restructurings, no plan by line was found. Only Cachan's page gives
  one (A11).
- The bus lines of the Mantes area at the RER E's opening: nothing for February 2027.
- Any timetable change for December 2027 (service annuel 2028): nothing published.
- A change of frequency on a metro or tram line in 2027: nothing found.
- Orlyval after line 18 reaches Orly: no decision found. It is in the feed, and stays in the 2027 network as things are.
- The mid-2026 diagnosis of the 15 metro projects: not found as a public document.
- A published frequency for lines 15 South and 18 in the sources read.
- Lines L and U and the TER stops of the 2027 service were not compared with the feed.

IDFM also has an open dataset of the routes of projects ("projets_lignes_idf", updated on 19 August 2026, seen on
data.gouv.fr). Its site's robots.txt closes the download address to scripts, so it was not fetched. Downloaded by hand, it
might give the routes for the extensions. What it holds for the metro is not known.

## Reading the files

- `part`: A by the end of 2027, L later than once announced (and the later GPE sections), B metro and RER beyond the GPE.
- `municipalities` is read from the station names, not from a source, except where a quote names them.
- `read_as`: page text, search extract, or refused.
- `check.csv`: the last run of the check.

## The check

Last run on 24 December 2026: 126 statements on 55 pages. 123 quotes found, 1 page refused (RATP), 2 rows without a quote
(the RER E project page and A16, both on iledefrance-mobilites.fr). None missing. In the first run iledefrance-mobilites.fr
refused all three of its rows. A quote found says that the page still has those words, not that the date will hold.
