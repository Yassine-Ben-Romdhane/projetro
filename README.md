# Chaîne céréalière · TP de recherche opérationnelle

Application Python et Streamlit. Trois solveurs Gurobi partagent un jeu JSON et les décisions des étapes précédentes.

## Exécuter

Depuis ce dossier, avec Python 3.12 à 3.14 et un environnement virtuel activé :

```sh
python -m pip install -r requirements.txt
python -m streamlit run app.py
```

Les dépendances sont indiquées dans requirements.txt. Gurobi fournit une licence limitée avec le paquet pip. Le jeu inclus tient dans ses limites. Voir [l’installation de Gurobi](https://support.gurobi.com/hc/en-us/articles/360044290292-How-do-I-install-Gurobi-for-Python) pour les autres environnements.

Dans l’interface, cliquer sur **Calculer et comparer**. Les scénarios de référence, demande +20 %, fermeture du premier silo et transport +30 % sont évalués ensemble. Les contrôles ajoutent une variante personnalisée. Le tableau affiche tout échec par étape. L’export JSON contient les entrées, paramètres, résultats et échecs. L’export CSV contient les expéditions du scénario affiché.

## Données

Le fichier [data/exemple.json](data/exemple.json) est synthétique. Il sert de modèle d’import. Les coûts sont en TND, les capacités et les quantités en tonnes. L’ordre de la liste des périodes définit la chronologie. Il faut une demande par combinaison client-produit-période, y compris pour les zéros. Une liaison identifie une option de transport du silo au client, avec une capacité réutilisable à chaque période. Les stocks de départ et de fin valent zéro.

## Modèles

1. **Localisation (PLNE)**. Ouvertures et affectations binaires sous budget et capacités. Objectif composé du coût d’ouverture et d’une approximation du transport au tarif le moins cher par paire admissible. L’ouverture retenue et les affectations alimentent la production.
2. **Production (PLM)**. Quantités et stocks continus, lancements binaires. Demandes agrégées par silo, produit et période. Capacités partagées, coût fixe de lancement et bilan de stock. La production et les stocks déterminent les quantités libérées à transmettre.
3. **Distribution (PL)**. Flux continus sur les liaisons des silos assignés. Capacités par liaison et période, livraisons égales aux demandes et expéditions bornées par les quantités libérées. Le coût total affiché additionne ouverture, production et transport réel. L’estimation de l’étape 1 n’y est pas comptée.

Chaque solveur minimise sa fonction objectif avec les décisions déjà fixées. Un résultat optimal par étape ne garantit pas un optimum global. Le programme arrête la chaîne si une étape ne renvoie pas le statut optimal.

Les exercices PyQt5 d’origine restent accessibles séparément via LinearProg.py en installant PyQt5, numpy, pandas et openpyxl. L’application céréalière utilise app.py.

## Rapports

- [Compte rendu technique](docs/rapport-professeur-roproject.pdf)
- [Guide et audit du projet](docs/guide-audit-roproject.pdf)

## Provenance

Projet de Yassine Ben Romdhane. Les exercices PyQt5 proviennent du [dépôt roproject](https://github.com/mohamedaminehamdi/roproject/tree/6166d15).
