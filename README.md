# Chaîne céréalière · TP de recherche opérationnelle

Application Python et Streamlit d’aide à la décision. Quatre modèles Gurobi partagent un même jeu de données et se transmettent leurs décisions. Un modèle conjoint prend ensuite toutes les décisions ensemble et mesure ce que coûte la résolution étape par étape.

## Exécuter

Depuis ce dossier, avec Python 3.12 à 3.14 et un environnement virtuel activé :

```sh
python -m pip install -r requirements.txt
python -m streamlit run app.py
```

Gurobi fournit avec le paquet pip une licence limitée à 2 000 variables et 2 000 contraintes. Les deux jeux fournis tiennent dans ces limites. Voir [l’installation de Gurobi](https://support.gurobi.com/hc/en-us/articles/360044290292-How-do-I-install-Gurobi-for-Python) pour une licence académique complète. Le fond de carte est téléchargé : la carte demande une connexion Internet, le reste fonctionne hors ligne.

Dans l’interface, cliquer sur **Calculer et comparer**. Six scénarios de référence sont résolus, plus un scénario personnalisé dès qu’un curseur est déplacé.

## Vérifier

```sh
python -m pip install pytest
python -m pytest -q
```

Les tests recalculent sans Gurobi chaque contrainte et chaque coût à partir des tableaux affichés, comparent le modèle conjoint à l’énumération des 27 affectations du jeu d’exemple, et parcourent l’interface.

## Données

| Fichier | Contenu |
|---|---|
| [data/exemple.json](data/exemple.json) | 3 silos, 3 clients, 2 produits, 5 blés, 4 périodes, 18 liaisons |
| [data/tunisie-etendu.xlsx](data/tunisie-etendu.xlsx) | 5 silos, 8 clients, 2 produits, 5 blés, 6 périodes, 80 liaisons |

Les deux jeux sont synthétiques. L’import accepte le JSON et Excel : le classeur a une feuille par liste du JSON (`periodes`, `silos`, `produits`, `bles`, `clients`, `liaisons`, `demandes`) et une feuille `parametres` avec la colonne `budget`. Les deux boutons « Modèle » de l’interface téléchargent un fichier prêt à modifier.

Les coûts sont en TND, les quantités en tonnes, les coordonnées en degrés. L’ordre des périodes définit la chronologie. Il faut une demande par combinaison client-produit-période, y compris pour les zéros. Les stocks de départ et de fin valent zéro.

## Modèles

1. **Localisation (PLNE)**. Ouverture des silos et affectation de chaque client, sous budget et capacités. Transmet les silos ouverts et les affectations.
2. **Production (PLM)**. Quantités et stocks continus, lancements binaires à coût fixe. Transmet les tonnes à fabriquer par silo, produit et période.
3. **Mélange (PL)**. Achat et assemblage des blés pour respecter protéines, humidité et vitrosité, sous disponibilité de chaque lot.
4. **Distribution (PL)**. Flux sur les liaisons des silos affectés, sous capacité par liaison et par période.

**Modèle conjoint (PLM)**. Les mêmes blocs de contraintes réunis dans un seul modèle. Son optimum est global. La chaîne peut coûter plus cher, ou échouer là où une solution existe : elle affecte les clients avant de connaître les stocks, donc elle exige que chaque silo couvre seul la demande de chaque période. Le modèle conjoint lève cette réserve et anticipe les pointes.

Quand un scénario est infaisable, l’application affiche le plus petit groupe de contraintes incompatibles (IIS de Gurobi).

## Fichiers

- `grain_data.py` : lecture JSON ou Excel et validation
- `grain_models.py` : blocs de contraintes, chaîne, modèle conjoint, scénarios
- `app.py` : interface
- `test_grain.py` : contrôles

Les PDF de `docs/` décrivent la première version. Leurs chiffres ne sont plus à jour.

Les exercices PyQt5 d’origine restent accessibles séparément via `LinearProg.py` en installant PyQt5, numpy, pandas et openpyxl.

## Provenance

Projet de Yassine Ben Romdhane. Les exercices PyQt5 proviennent du [dépôt roproject](https://github.com/mohamedaminehamdi/roproject/tree/6166d15).
