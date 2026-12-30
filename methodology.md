À la mémoire de Maxime Wagner, Abdoulaye Soumahoro, Franck Michel, João Baptista Fernandes Miranda et Seydou Fofana, qui ont perdu la vie sur les chantiers du Grand Paris Express entre 2020 et 2023.

Une carte conçue et réalisée par Alban Ceau. Pour chaque gare du Grand Paris Express, une page résume ce que change sa ligne : https://transports.albanceau.com/gares/

La carte montre jusqu'où l'on va en transports en commun et à pied depuis n'importe quel point d'Île-de-France, aujourd'hui et avec les nouvelles lignes. Cette page dit comment lire ses temps de trajet, comment ils sont calculés, et d'où viennent les données.

## Lire les temps de trajet

Les temps de trajet de la carte sont des temps médians, calculés sur les horaires publiés. Ce ne sont pas des garanties : un mauvais jour, un trajet peut être bien plus long, selon les retards et les suppressions.

La carte propose deux voyageurs. Le premier correspond au « Parisien typique », qui part sans regarder d'horaires, mais choisit le trajet le plus rapide possible pour sa minute de départ. C'est le temps par défaut, la médiane des temps de trajet, pour un départ à chaque minute sur une heure. Ce temps est quelque peu optimiste, étant donné que ce passager modèle est supposé connaître parfaitement les horaires, et peut, dans certains cas, ajuster son itinéraire en fonction de ceux-ci, tandis que les usagers réels ont davantage tendance à s'en tenir à un itinéraire donné pour un trajet donné. Dans le modèle, cet usager cherche également une seule chose : l'itinéraire le plus rapide, sans tenir compte de la fiabilité, du confort ou du nombre de correspondances. Il peut ainsi « préférer » un itinéraire comprenant trois ou quatre correspondances, dont une via Châtelet, s'il lui permet de gagner une seule minute.

Le second, celui du départ calé sur l'horaire, prépare son trajet avec un calculateur d'itinéraires, comme celui d'Île-de-France Mobilités. Il prévoit donc les temps de correspondance que déclare Île-de-France Mobilités, marge comprise, 2 minutes pour reprendre une autre ligne au même arrêt, et la marche plus 2 minutes là où rien n'est déclaré. Quand rien ne repasse vers son premier arrêt de correspondance avant 15 minutes, il part 3 minutes plus tôt que nécessaire, pour se donner une marge. Puis il suit les arrêts prévus, avec les temps de correspondance du modèle. Une fois en route, il fait comme le premier voyageur : il n'attend pas le train ou le bus prévu, il monte dans celui qui arrive le premier à son prochain arrêt prévu, quelle que soit sa ligne. Il arrive donc plus tôt que prévu si la correspondance est plus courte, plus tard si elle est plus longue. Son temps va du moment où il part à son arrivée, sans attente au départ. La carte donne la médiane de ces temps sur les trajets de l'heure, chacun compté une fois. Il peut donc arriver plus tard que son calculateur ne le prévoyait. La version fine de la carte, quand on zoome, suit la même règle pour ce voyageur. C'est un usager assez difficile à spécifier, et je n'ai pas encore totalement fixé les règles qui régissent son comportement : il se peut donc que certains comportements de cet usager algorithmique semblent un peu étranges.

Pour ce qui est des nombres d'habitants et d'emplois, ce sont ceux d'aujourd'hui (Filosofi 2021, recensement 2023) dans tous les réseaux : les chiffres de fin 2027, fin 2029 et 2031 comparent des réseaux, pas des années. Ils ne comptent ni les logements et les emplois qui viendront autour des nouvelles gares (quartiers de gare, opérations d'aménagement), ni l'évolution de la population d'ici là. Les gains affichés mesurent donc ce que le réseau change pour la région telle qu'elle est. Ce qu'ils deviendront dépend aussi de ce qui sera construit. Les alentours de la gare du Triangle de Gonesse, par exemple, apparaissent comme vides pour le moment dans les données, mais font l'objet de projets d'aménagement, et il est improbable que la gare desserve des champs à terme.

Dans l'ouest de la région, certains trajets s'allongent à partir de fin 2027 : le RER E vers Mantes-la-Jolie remplace des trains de la ligne J, plus rapides vers Saint-Lazare. À partir de 2030, les trajets au-delà de Bry - Villiers - Champigny s'allongent aussi, de 1 min 40 au plus pour un même train. Ces pertes ne sont pas colorées sur les cartes. Elles sont approximatives, l'horaire du RER E n'étant pas encore publié.

## Comment ils sont calculés

### Un réseau sans fermetures

L'horaire utilisé est fictif : tout le réseau est supposé fonctionner, à l'heure. C'est un choix. Les retards se répartissent dans l'espace et peuvent se concentrer dans le temps. Les fermetures se répartissent dans le temps et se concentrent dans l'espace. Or la carte montre l'espace : les travaux d'un soir ou d'une semaine y dessineraient un trou qui ne dit rien de la desserte habituelle. Cela peut trouver ses limites, par exemple pour ce qui est des travaux en soirée sur les RER B et C, qui durent depuis plusieurs années.

Les horaires complets pour un jour de semaine servent de point de départ pour les calculs de la carte. Je les télécharge régulièrement pour mettre la carte à jour, il est donc possible qu'il y ait de légers changements dans les chiffres d'accès d'une semaine à l'autre. Pour les soirées où la desserte est coupée pour travaux, une règle est utilisée pour « remplir » les trous laissés par la coupure : les départs de l'heure correspondante du samedi soir le plus fourni sont utilisés pour compléter les horaires. Une ligne sans aucun horaire dans les deux semaines est générée comme celles du Grand Paris Express, à partir de son dernier jour de semaine ordinaire. Il s'agit d'une approximation, liée au fait que la carte montre avant tout l'infrastructure. Le modèle comprend donc un biais par rapport aux horaires, qui va toujours dans la même direction : des circulations fictives peuvent être insérées, mais aucune n'est enlevée, sauf les bus de remplacement, et la carte est donc optimiste. Là encore, elle montre les trajets pour quand « tout va bien », et sur un réseau de la taille de celui de l'Île-de-France, il y a inévitablement des modifications de circulation et des travaux à un moment ou un autre.

### Retards

Les temps ne comptent pas les retards. Une méthode pour les compter est en préparation, mais elle demande de collecter les données de circulation en temps réel sur quelques semaines.

### Accès aux quais et correspondances

Le GTFS d'Île-de-France Mobilités donne un temps de marche entre chaque accès et son quai, mais ce temps suit la ligne droite, à plat : il ne compte ni les escaliers ni les escalators. La carte garde ses accès mais recalcule ce temps avec une seule règle, la marche en station. Dans une station, on ne marche jamais droit : la carte compte un zigzag, √2 fois la ligne droite, mais à la vitesse de marche de la rue, 4,8 km/h. À cette vitesse, monter et descendre se fait à 0,25 mètre par seconde (la vitesse de marche et la vitesse dans les escaliers peuvent être ajustées à partir du même paramètre). Dans les gares du Grand Paris Express, l'accès compte 36,5 secondes à plat (la médiane des accès des prolongements de la ligne 14) plus la même durée par mètre, à l'entrée comme à la sortie : ces gares n'ont qu'un point dans le modèle, sans quai. Les quais aériens comptent leur hauteur de la même façon, et les gares du Câble C1 une volée d'escalier, par hypothèse.

Île-de-France Mobilités ne communique qu'un point par arrêt, parfois partagé par plusieurs lignes. Ici, la méthode génère plutôt un quai à partir des voies ferrées cartographiées sur OpenStreetMap et du point d'arrêt d'Île-de-France Mobilités, et considère que tout voyageur ayant atteint le quai peut monter dans un train ou un tram, mais compte une demi-longueur de quai à la descente. La hauteur des quais par rapport aux entrées n'est pas disponible en données ouvertes. Pour les stations au-dessus du sol, il est en principe possible d'utiliser les données ouvertes LiDAR HD pour déterminer le temps perdu dans les escaliers à la seconde près, mais j'ai choisi de garder des hauteurs et profondeurs approximatives pour le moment.

Les correspondances sont calculées selon la même méthode que le temps d'accès au quai depuis une entrée donnée, avec au moins 8 mètres de dénivelé, pour compter la montée et la descente nécessaires pour franchir une voie. Là encore, ce sont des approximations, mais qui me semblent plus réalistes que les temps donnés par Île-de-France Mobilités.

Entre le Grand Paris Express et les lignes existantes, la carte prend les temps de correspondance prévus par la Société du Grand Paris. Quand aucun temps n'est publié et que le quai est à moins de 300 mètres, elle applique la règle des autres correspondances, sans la demi-longueur de quai : l'emplacement de ces gares dans le modèle est déjà un point arbitraire. Plus loin, le trajet passe par la rue. À Val de Fontenay, changer entre la ligne 15 et le RER A compte ainsi 3 min 28.

Les hauteurs des quais, les temps d'accès depuis chaque entrée, et les temps de correspondance estimés sont visibles sur https://transports.albanceau.com/stations/. Ce sont des hypothèses du modèle, qui ne doivent pas être utilisées comme une source d'information concernant les distances verticales réelles entre les entrées des stations et leurs quais.

### Arrêt du RER E et de la ligne P à Bry - Villiers - Champigny

La gare qui doit ouvrir en 2030 sur les voies du RER E et de la ligne P, en correspondance avec la ligne 15, est comptée dans le réseau de 2031. Par hypothèse, tous les trains qui y passent s'y arrêtent et y perdent 1 min 40, la moyenne des études du projet, sans que leurs horaires changent du côté de Paris. Les horaires des bus ne sont pas adaptés à ces nouveaux passages. La correspondance avec la ligne 15 compte 4 min 30, le temps prévu par la Société du Grand Paris pour le RER E.

### Horaires du Grand Paris Express

Les fréquences, l'amplitude horaire (5 h 30 – 0 h 30) et le temps d'accès aux quais des nouvelles gares sont des hypothèses de ce projet, pas des données de la Société des grands projets.

## Sources des données

### Population, emplois et territoire

- **Filosofi 2021, carroyage de 200 m** (INSEE) : nombre d'habitants par carreau. Filosofi compte les personnes des ménages fiscaux. Les personnes vivant en communauté (résidences étudiantes, Ehpad, prisons…) n'y figurent pas, d'où 11,8 millions d'habitants contre 12,3 millions au recensement de 2021.
- **Recensement 2023, emplois au lieu de travail** (INSEE) : nombre d'emplois par commune et par arrondissement de Paris (6,03 millions au total).
- **Répertoire Sirene, établissements actifs** (INSEE) : répartition des emplois de chaque commune entre ses établissements géolocalisés, selon leur tranche d'effectif.
- **Contours administratifs des communes** (Etalab, d'après Admin Express de l'IGN) : limites de la région, des départements et des communes.

L'emploi par carreau est une estimation, pas une observation. Le total de chaque commune est celui du recensement. À l'intérieur de la commune, il est réparti entre les établissements Sirene selon leur tranche d'effectif. Les établissements sans salarié comptent pour un quart d'emploi, les sociétés civiles immobilières et les holdings sans salarié pour zéro. Le résultat est fiable à l'échelle de plusieurs communes, indicatif à l'échelle d'un carreau : un établissement qui déclare au siège des salariés travaillant ailleurs dans la commune concentre à tort leurs emplois.

### Réseau de transport

- **Horaires théoriques des transports en commun au format GTFS** (Île-de-France Mobilités) : lignes, arrêts, horaires, correspondances, accès aux gares, tracé des lignes de bus. Les champs d'accessibilité en fauteuil roulant des arrêts et des courses servent au réseau sans marches. Un seul jour de semaine est retenu, complété par d'autres jours là où il manque des trains ou des lignes.
- **OpenStreetMap, extrait Île-de-France** (contributeurs OpenStreetMap, diffusé par Geofabrik) : réseau piéton, y compris les escaliers, rampes et étiquettes d'accessibilité pour le réseau sans marches. Île-de-France Mobilités ne dit pas quels accès d'une gare sont accessibles en fauteuil : un accès qu'OpenStreetMap marque inaccessible (wheelchair=no) est donc retiré du réseau sans marches. Un quai qui n'a plus aucun accès est fermé, sauf si Île-de-France Mobilités le dit accessible, comme le RER A à Nation, dont l'ascenseur n'est pas un accès étiqueté. Là où aucune des deux sources ne dit rien, l'accès compte comme accessible. Pour les arrêts, la règle dépend du mode. Une gare de métro, de RER ou de Transilien ne compte que si Île-de-France Mobilités la dit accessible, parce que beaucoup de grandes gares sans ascenseur, comme Saint-Michel Notre-Dame, ne sont pas notées du tout. Un arrêt de bus compte sauf s'il est dit inaccessible, et tous les trams sont accessibles.
- **Accès aux gares et stations** (Île-de-France Mobilités, jeu de données des accès) : les cinq accès du Forum des Halles à la gare RER de Châtelet - Les Halles, absents du GTFS, et l'entrée de la gare du RER C de Pereire - Levallois, que le GTFS ne relie qu'à la ligne 3.

### Information trafic

- **Messages d'information trafic** (Île-de-France Mobilités, PRIM) : lignes, dates et heures des travaux.

### Grand Paris Express

- **Localisation des gares du Grand Paris Express (2016)** (Société du Grand Paris, aujourd'hui Société des grands projets).
- **Temps de parcours intergares prévisionnels (2015)**, arrêts compris (Société du Grand Paris). La ligne 15 Est n'en a pas : ses temps sont estimés d'après la distance entre gares, à partir des lignes 15 Sud et Ouest.
- **Temps de correspondance prévisionnels avec le réseau existant (2015)** (Société du Grand Paris).
- **Tracé et localisation des gares de la ligne 15 Sud** (Société du Grand Paris) : dessin de la ligne sur la carte.
- **Gare de Bry - Villiers - Champigny (RER E et ligne P)** : trains qui s'y arrêtent et ouverture en 2030 (Région Île-de-France, délibération CP 2025-213, SNCF Réseau), temps ajouté aux trains (contre-expertise du dossier d'enquête publique, Commissariat général à l'investissement, 2017).
- **Calendrier de mise en service** (Société des grands projets, grandparisexpress.fr, septembre 2026) : lignes ouvertes dans chacun des réseaux fin 2027, fin 2029 et 2031.

### Carte en ligne

Ces services sont appelés par la carte au moment de la consultation. Leurs données ne font pas partie du projet.

- **Fond de carte** : tuiles OpenFreeMap (style Positron), données OpenStreetMap.
- **Recherche d'adresse** : service de géocodage de la Géoplateforme de l'IGN (Base Adresse Nationale).

### Vérification

- **Calculateur d'itinéraires d'Île-de-France Mobilités** (API PRIM) : comparaison de nos temps de trajet avec les siens sur un échantillon de trajets. Ses réponses ne sont pas publiées.

## Licences et mentions

- Données INSEE, Etalab et Société des grands projets : Licence Ouverte 2.0.
- Horaires d'Île-de-France Mobilités (GTFS) : contient des informations de [Horaires prévus sur les lignes de transport en commun d'Ile-de-France (GTFS Datahub)](https://data.iledefrance-mobilites.fr/explore/dataset/offre-horaires-tc-gtfs-idfm/), présentement mises à disposition aux conditions de la « [Licence Mobilités](https://cloud.fabmob.io/s/eYWWJBdM3fQiFNm) ». La carte utilise ce flux avec des corrections sourcées : le flux corrigé et la méthode qui le produit (dossier corrections/ et corrections.py) seront publiés avec le code, sous la même licence.
- Accès, relations d'accès et zones d'arrêts d'Île-de-France Mobilités : Licence Ouverte 2.0.
- OpenStreetMap : © les contributeurs d'OpenStreetMap, Open Database License (ODbL). Les blocs de rues diffusés avec la carte sont une base de données dérivée d'OpenStreetMap et sont publiés sous la même licence.
- Moteur de calcul : en grande partie traduit de [Conveyal R5](https://github.com/conveyal/r5), © 2020-2025 Conveyal LLC, licence MIT. Les mentions et licences de tous les projets dont le code est repris sont dans [licences.txt](https://transports.albanceau.com/licences.txt).
- Géocodage : IGN, Géoplateforme. Base Adresse Nationale sous Licence Ouverte 2.0.
- Mesure d'audience anonyme, sans cookie : Cloudflare Web Analytics.
