"""Validation et chargement des données de la chaîne céréalière."""
from dataclasses import dataclass, fields
from io import BytesIO
import json
import math
from pathlib import Path

import pandas as pd


@dataclass(frozen=True)
class Silo:
    id: str
    ouverture: float
    capacite: float
    stockage: float
    surcout: float
    lat: float
    lon: float


@dataclass(frozen=True)
class Produit:
    id: str
    fabrication: float
    lancement: float
    stockage: float
    rendement: float
    proteines_min: float
    humidite_max: float
    vitrosite_min: float


@dataclass(frozen=True)
class Ble:
    id: str
    origine: str
    prix: float
    proteines: float
    humidite: float
    vitrosite: float
    disponibilite: float


@dataclass(frozen=True)
class Liaison:
    id: str
    silo: str
    client: str
    cout: float
    capacite: float


@dataclass(frozen=True)
class Donnees:
    periodes: tuple
    silos: dict
    produits: dict
    bles: dict
    clients: dict
    liaisons: dict
    demandes: dict
    budget: float


def identifiant(valeur, champ):
    if not isinstance(valeur, str) or not valeur.strip():
        raise ValueError(f"{champ} doit être un texte non vide.")
    valeur = valeur.strip()
    if valeur == "*":
        raise ValueError(f"{champ} utilise un identifiant réservé (*).")
    return valeur


def nombre(valeur, champ):
    if type(valeur) not in (int, float) or not math.isfinite(valeur) or valeur < 0:
        raise ValueError(f"{champ} doit être un nombre fini et positif ou nul.")
    return float(valeur)


def position(ligne, cle):
    """Latitude et longitude en degrés, seules grandeurs autorisées à être négatives."""
    for champ, borne in (("lat", 90), ("lon", 180)):
        valeur = ligne[champ]
        if type(valeur) not in (int, float) or not abs(valeur) <= borne:
            raise ValueError(f"{cle}.{champ} doit être compris entre -{borne} et {borne}.")
    return float(ligne["lat"]), float(ligne["lon"])


def liste(objet, champ):
    valeur = objet[champ]
    if not isinstance(valeur, list) or not valeur:
        raise ValueError(f"{champ} doit être une liste non vide.")
    return valeur


def uniques(valeurs, champ):
    valeurs = tuple(valeurs)
    if len(valeurs) != len(set(valeurs)):
        raise ValueError(f"Doublon dans {champ}.")
    return valeurs


def depuis_excel(contenu):
    """Un classeur a une feuille par liste du JSON, plus « parametres » (colonne budget)."""
    try:
        feuilles = pd.read_excel(BytesIO(contenu), sheet_name=None)
    except Exception as erreur:  # openpyxl lève des types variés sur un fichier abîmé
        raise ValueError(f"Classeur Excel illisible ({erreur}).") from erreur
    doc = {nom: feuille.to_dict("records") for nom, feuille in feuilles.items()}
    doc["periodes"] = [ligne["id"] for ligne in doc["periodes"]]
    doc["budget"] = doc.pop("parametres")[0]["budget"]
    return doc


def vers_excel(contenu):
    """Convertit un jeu JSON en classeur importable par depuis_excel."""
    doc = json.loads(contenu)
    doc["periodes"] = [{"id": p} for p in doc["periodes"]]
    doc["parametres"] = [{"budget": doc.pop("budget")}]
    sortie = BytesIO()
    with pd.ExcelWriter(sortie) as classeur:
        for nom, lignes in doc.items():
            pd.DataFrame(lignes).to_excel(classeur, sheet_name=nom, index=False)
    return sortie.getvalue()


def lire(contenu):
    """Document brut, depuis un classeur .xlsx (archive zip) ou un texte JSON."""
    return depuis_excel(contenu) if contenu[:2] == b"PK" else json.loads(contenu)


def charger(contenu):
    try:
        doc = lire(contenu)
        periodes = uniques((identifiant(v, "période") for v in liste(doc, "periodes")), "periodes")
        clients = {}
        for ligne in liste(doc, "clients"):
            cle = identifiant(ligne["id"], "client")
            if cle in clients:
                raise ValueError(f"Client en double ({cle}).")
            clients[cle] = position(ligne, cle)
        silos = {}
        for ligne in liste(doc, "silos"):
            cle = identifiant(ligne["id"], "silo")
            if cle in silos:
                raise ValueError(f"Silo en double ({cle}).")
            silos[cle] = Silo(cle, *(nombre(ligne[k], f"{cle}.{k}") for k in
                                     ("ouverture", "capacite", "stockage", "surcout")),
                              *position(ligne, cle))
        produits = {}
        for ligne in liste(doc, "produits"):
            cle = identifiant(ligne["id"], "produit")
            if cle in produits:
                raise ValueError(f"Produit en double ({cle}).")
            produits[cle] = Produit(cle, *(nombre(ligne[k], f"{cle}.{k}") for k in
                                           ("fabrication", "lancement", "stockage", "rendement",
                                            "proteines_min", "humidite_max", "vitrosite_min")))
            if not 0 < produits[cle].rendement <= 1:
                raise ValueError(f"{cle}.rendement doit être compris entre 0 (exclu) et 1.")
        bles = {}
        for ligne in liste(doc, "bles"):
            cle = identifiant(ligne["id"], "blé")
            if cle in bles:
                raise ValueError(f"Blé en double ({cle}).")
            if ligne["origine"] not in ("Local", "Import"):
                raise ValueError(f"{cle}.origine doit valoir Local ou Import.")
            bles[cle] = Ble(cle, ligne["origine"], *(nombre(ligne[f.name], f"{cle}.{f.name}")
                                                     for f in fields(Ble)[2:]))
        liaisons = {}
        for ligne in liste(doc, "liaisons"):
            cle = identifiant(ligne["id"], "liaison")
            silo = identifiant(ligne["silo"], "silo de la liaison")
            client = identifiant(ligne["client"], "client de la liaison")
            if cle in liaisons or silo not in silos or client not in clients:
                raise ValueError(f"Liaison en double ou référence inconnue ({cle}).")
            liaisons[cle] = Liaison(cle, silo, client, nombre(ligne["cout"], f"{cle}.cout"),
                                    nombre(ligne["capacite"], f"{cle}.capacite"))
        demandes = {}
        for ligne in liste(doc, "demandes"):
            client, produit, periode = (identifiant(ligne[k], k) for k in ("client", "produit", "periode"))
            cle = client, produit, periode
            if cle in demandes or client not in clients or produit not in produits or periode not in periodes:
                raise ValueError(f"Demande en double ou référence inconnue ({cle}).")
            demandes[cle] = nombre(ligne["tonnes"], f"{cle}.tonnes")
        attendues = {(c, p, t) for c in clients for p in produits for t in periodes}
        manquantes = attendues - demandes.keys()
        if manquantes:
            exemple = min(manquantes)
            raise ValueError(f"{len(manquantes)} demande(s) manquante(s), dont {exemple}. Utiliser 0 si nécessaire.")
        return Donnees(periodes, silos, produits, bles, clients, liaisons, demandes, nombre(doc["budget"], "budget"))
    except (json.JSONDecodeError, UnicodeDecodeError) as erreur:
        raise ValueError(f"Fichier JSON illisible ({erreur}).") from erreur
    except (KeyError, IndexError, TypeError, OverflowError) as erreur:
        raise ValueError(f"Structure du jeu invalide ou champ manquant ({erreur}).") from erreur


EXEMPLE = Path(__file__).parent / "data" / "exemple.json"
