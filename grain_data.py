"""Validation et chargement des données de la chaîne céréalière."""
from dataclasses import dataclass
import json
import math
from pathlib import Path


@dataclass(frozen=True)
class Silo:
    id: str
    ouverture: float
    capacite: float
    stockage: float
    surcout: float


@dataclass(frozen=True)
class Produit:
    id: str
    fabrication: float
    lancement: float
    stockage: float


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
    clients: tuple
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


def charger(contenu):
    try:
        doc = json.loads(contenu)
        periodes = uniques((identifiant(v, "période") for v in liste(doc, "periodes")), "periodes")
        clients = uniques((identifiant(v, "client") for v in liste(doc, "clients")), "clients")
        silos = {}
        for ligne in liste(doc, "silos"):
            cle = identifiant(ligne["id"], "silo")
            if cle in silos:
                raise ValueError(f"Silo en double ({cle}).")
            silos[cle] = Silo(cle, *(nombre(ligne[k], f"{cle}.{k}") for k in
                                     ("ouverture", "capacite", "stockage", "surcout")))
        produits = {}
        for ligne in liste(doc, "produits"):
            cle = identifiant(ligne["id"], "produit")
            if cle in produits:
                raise ValueError(f"Produit en double ({cle}).")
            produits[cle] = Produit(cle, *(nombre(ligne[k], f"{cle}.{k}") for k in
                                           ("fabrication", "lancement", "stockage")))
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
        return Donnees(periodes, silos, produits, clients, liaisons, demandes, nombre(doc["budget"], "budget"))
    except (KeyError, TypeError, OverflowError) as erreur:
        raise ValueError(f"Structure JSON invalide ou champ manquant ({erreur}).") from erreur


EXEMPLE = Path(__file__).parent / "data" / "exemple.json"
