# PMU Analyse — données de courses hippiques en Python

[![Tests Python](https://github.com/dokor/pmu-analyse/actions/workflows/tests.yml/badge.svg)](https://github.com/dokor/pmu-analyse/actions/workflows/tests.yml)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/downloads/)
[![SQLite](https://img.shields.io/badge/SQLite-base_locale-003B57?logo=sqlite&logoColor=white)](https://www.sqlite.org/)

**PMU Analyse** est un outil Python de collecte de données hippiques depuis l'API PMU.
Il enregistre les **réunions, courses, résultats et participants** dans une base **SQLite**,
pour constituer un historique de courses et préparer vos analyses statistiques.

Les réimports actualisent les résultats et les horaires tout en conservant l'identité des courses.
Le programme s'utilise en ligne de commande sous Windows, Linux et macOS, avec Python 3.11 ou supérieur.

**English:** Python data collector for PMU horse racing: race meetings, races, results and runners,
stored in SQLite for historical datasets and statistical analysis.

## Fonctionnalités

- Collecte des réunions et courses hippiques sur une période de votre choix.
- Enregistrement des hippodromes, pays, horaires, distances, disciplines et ordres d'arrivée.
- Collecte optionnelle des participants : chevaux, drivers/jockeys et autres données du JSON PMU.
- Mise à jour des résultats lors d'un réimport, sans recréer les courses déjà identifiées.
- Stockage local SQLite avec SQLAlchemy, transactions et contraintes d'intégrité.
- Appels HTTP avec timeout, tentatives limitées et gestion des erreurs.
- Tests automatisés et GitHub Actions sous Linux et Windows.

Ce dépôt fournit le socle de collecte pour explorer des données de **turf**, construire un jeu de
données de **courses hippiques** ou préparer un projet d'analyse des **résultats PMU**.
Le modèle de prédiction et la génération de pronostics restent des évolutions futures.

## Sommaire

- [Installation](#installation)
- [Collecter des courses](#collecter-des-courses)
- [Explorer les résultats avec SQL](#explorer-les-résultats-avec-sql)
- [Données et garanties](#données-et-garanties)
- [Vérification](#vérification)
- [Organisation](#organisation)
- [Contribuer](#contribuer)

## Installation

Python **3.11 ou supérieur** est requis.

```powershell
git clone https://github.com/dokor/pmu-analyse.git
cd pmu-analyse
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
```

Sous Linux/macOS, créer l'environnement avec `python3 -m venv .venv` puis utiliser
`.venv/bin/python` à la place de `.\.venv\Scripts\python.exe`.
Si `py` n'est pas disponible, utiliser le chemin de votre installation Python.

## Collecter des courses

```powershell
.\.venv\Scripts\python.exe main.py --start-date 2024-01-01 --end-date 2024-01-02
```

Les deux dates sont **incluses**. La base est créée dans `data/pmu_data.db`,
relativement au répertoire courant. Ses dossiers parents sont créés automatiquement.
Après installation, la commande `pmu-analyse` est également disponible dans l'environnement virtuel.

```powershell
.\.venv\Scripts\pmu-analyse.exe --start-date 2024-01-01 --end-date 2024-01-01 --participants --db-path data/courses.db --log-file logs/collecte.log
```

Options principales :

| Option | Comportement |
| --- | --- |
| `--start-date`, `--end-date` | Dates obligatoires au format `AAAA-MM-JJ` |
| `--db-path` | Fichier SQLite, par défaut `data/pmu_data.db` |
| `--participants` | Appel supplémentaire par course et stockage du JSON de chaque participant |
| `--timeout` | Délai de connexion/lecture HTTP, 20 secondes par défaut |
| `--retries` | Tentatives supplémentaires, 2 par défaut, soit au maximum 3 appels par URL |
| `--max-reunions` | Limite de sécurité par jour, 100 par défaut ; l'atteindre interrompt la collecte |
| `--log-file` | Logs dans un fichier avec rotation à 5 Mo et deux archives |
| `--verbose` | Logs de diagnostic |

La collecte s'arrête pour la journée au premier HTTP **204**, conformément au protocole du
prototype. Les erreurs réseau, timeouts et HTTP 429/500/502/503/504 entraînent une nouvelle
tentative sur **la même URL**, avec attente progressive et prise en compte de `Retry-After`
(attente plafonnée à 60 secondes). Une autre erreur HTTP, un JSON invalide ou l'épuisement
des tentatives interrompt la commande avec un code de sortie **1**. Des arguments invalides
donnent le code **2** ; une collecte terminée donne **0**.

Les réunions déjà enregistrées restent disponibles si une réunion suivante échoue.
Une relance sur la même période reprend en actualisant les lignes existantes.
Le bilan compte les réunions, courses et participants traités, y compris les mises à jour.

## Explorer les résultats avec SQL

Après la collecte, ouvrir le fichier SQLite dans votre outil habituel ou avec la commande
`sqlite3 data/pmu_data.db`, si le client SQLite est installé. Cette requête liste les courses,
leur hippodrome et leur ordre d'arrivée :

```sql
SELECT
    r.jourReunion AS jour,
    r.numOfficiel AS reunion,
    c.numOrdre AS course,
    h.libelleCourt AS hippodrome,
    c.libelle,
    c.distance,
    c.discipline,
    c.ordreArrivee
FROM pmu_courses AS c
JOIN pmu_reunions AS r ON r.id = c.reunion_id
JOIN pmu_hippodromes AS h ON h.code = c.hippodrome_code
ORDER BY r.jourReunion, r.numOfficiel, c.numOrdre;
```

Les participants collectés avec `--participants` sont disponibles dans `pmu_participants`.
Le champ `data` conserve le JSON du participant, relié à sa course par `course_id`.

## Données et garanties

- Une transaction regroupe pays, hippodrome, réunion, courses et participants d'une réunion.
  Une erreur annule toutes les écritures de cette réunion et ferme la session.
- La clé d'une réunion est `(jourReunion, numOfficiel)`. La clé d'une course est
  `(reunion_id, numOrdre)` : modifier son horaire ne crée pas une nouvelle course.
  Les participants sont identifiés par `(course_id, numPmu)`.
- Les références et les résultats sont actualisés sur réimport ; les champs optionnels absents d'une
  réponse partielle restent conservés. Une liste de résultats explicitement vide remplace
  la valeur précédente. Les participants absents d'une réponse ne sont pas supprimés.
- Les JSON d'entrée ne sont pas modifiés. Les champs non modélisés sont ignorés pour les
  réunions/courses ; le JSON complet de chaque participant est conservé dans `pmu_participants.data`.
- Les instants sont manipulés en UTC avec fuseau en Python et stockés en UTC dans SQLite.
  `jourReunion` conserve séparément la date du programme à partir de `dateReunion` et du
  `timezoneOffset` PMU, exprimé en millisecondes. Ainsi, le 1er janvier à minuit en France
  reste rattaché au 1er janvier, même si son instant UTC est le 31 décembre à 23 h.
- Les clés étrangères et les index d'unicité sont activés. Aucun accès réseau ni aucune
  création de base n'ont lieu à l'import des modules.

### Base du prototype

Le fichier historique `database/db/pmu_data.db` est conservé comme exemple.
La commande utilise une **nouvelle base** par défaut.

Pour réutiliser une base du prototype, en conserver d'abord une copie puis passer son chemin
avec `--db-path`. L'initialisation ajoute les colonnes/index nécessaires et la table des
participants sans supprimer les anciennes lignes. Les anciennes références réunion → pays
et hippodrome perdues par le prototype sont réparées lors du réimport des réunions.

Les rattachements de courses impossibles à déterminer avec certitude restent vides :
le réimport peut les rétablir en retrouvant l'ancienne course par son horaire et son hippodrome.
Les bases contenant déjà des doublons incompatibles avec les index produisent une erreur,
sans dédoublonnage automatique.

## Vérification

Installer les outils de développement puis lancer :

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
```

Les tests utilisent les réponses JSON fournies et des bases temporaires. Ils couvrent les
réimports, résultats, changements d'horaire, dates/fuseaux, transactions, migration de la base
historique, participants et erreurs HTTP. Un serveur HTTP local exerce aussi la commande
de bout en bout avec le vrai client Requests et SQLite. Aucun test ne dépend de l'API publique.

GitHub Actions exécute ces vérifications sous Linux et Windows, avec Python 3.11 et 3.13.
La disponibilité et le schéma de l'API PMU publique restent des dépendances externes.

## Organisation

- `main.py` : arguments, logs et codes de sortie.
- `scrapping/scrapping.py` : appels API, tentatives et bilan.
- `data_traitement/traitement.py` : validation, dates et transaction d'une réunion.
- `database/` : modèles, migration du prototype et écritures.
- `example_response/` : exemples PMU utilisés par les tests.
- `tests/` : tests unitaires et d'intégration.

## Contribuer

Les [issues](https://github.com/dokor/pmu-analyse/issues) permettent de signaler un bug,
une évolution du schéma de l'API PMU ou une idée d'amélioration. Pour une contribution,
décrire le comportement attendu et joindre un exemple JSON reproductible si possible.
Avant de proposer une pull request, lancer les tests et les vérifications Ruff ci-dessus.

Pistes d'évolution : export CSV, indicateurs statistiques par cheval ou hippodrome,
exploration des historiques et évaluation de modèles de prédiction sur des données séparées
dans le temps.

PMU Analyse est un projet indépendant, sans affiliation avec PMU.
