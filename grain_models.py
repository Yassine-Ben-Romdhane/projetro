"""Chaîne de résolution PLNE → PLM → PL → PL et modèle conjoint, avec gurobipy.

Chaque bloc de contraintes est écrit une seule fois. La chaîne l'alimente avec les
décisions déjà fixées en amont, le modèle conjoint avec les variables elles-mêmes.
"""
from dataclasses import dataclass
import gurobipy as gp
from gurobipy import GRB

from grain_data import Donnees


@dataclass(frozen=True)
class Scenario:
    nom: str
    demande: float = 1.0
    transport: float = 1.0
    importation: float = 1.0
    budget: float = 1.0
    fermeture: str | None = None


@dataclass
class Resultat:
    scenario: Scenario
    ouverts: tuple
    affectations: dict
    production: list
    melange: list
    expeditions: list
    couts: dict
    demande: float

    @property
    def total(self):
        return sum(self.couts.values())

    @property
    def livrees(self):
        return sum(ligne["Tonnes"] for ligne in self.expeditions)


class EchecOptimisation(Exception):
    def __init__(self, etape, statut, detail=""):
        self.etape = etape
        self.statut = statut
        super().__init__(f"{etape} · {statut}" + (f" — {detail}" if detail else ""))


def conflit(modele):
    """Plus petit groupe de contraintes incompatibles (IIS), regroupé par libellé."""
    modele.computeIIS()
    groupes = {}
    for contrainte in modele.getConstrs():
        if contrainte.IISConstr:
            libelle, _, detail = contrainte.ConstrName.partition(" : ")
            groupes.setdefault(libelle, []).append(detail)
    return "Contraintes incompatibles : " + " ; ".join(
        libelle + (f" ({', '.join(details[:4])}{'…' if len(details) > 4 else ''})" if details[0] else "")
        for libelle, details in groupes.items())


def optimiser(modele, etape, objectif):
    modele.setObjective(objectif, GRB.MINIMIZE)
    modele.optimize()
    if modele.Status != GRB.OPTIMAL:
        statuts = {GRB.INFEASIBLE: "Infaisable", GRB.TIME_LIMIT: "Temps limite"}
        raise EchecOptimisation(etape, statuts.get(modele.Status, f"Statut Gurobi {modele.Status}"),
                                conflit(modele) if modele.Status == GRB.INFEASIBLE else "")


# --- Blocs de contraintes -------------------------------------------------------------

def bloc_localisation(m, d, scenario, demandes, reserve=True):
    """reserve : chaque silo doit couvrir seul chaque période, sans compter sur ses stocks.

    La chaîne en a besoin, car elle affecte les clients avant de connaître les stocks. Le modèle
    conjoint s'en passe : il anticipe les pointes, et la production borne déjà chaque silo.
    """
    par_client = {(c,t): sum(demandes[c,p,t] for p in d.produits) for c in d.clients for t in d.periodes}
    paires = {}
    for lien in d.liaisons.values():
        paires.setdefault((lien.silo, lien.client), []).append(lien)
    eligibles = {paire: min(l.cout for l in liens) for paire, liens in paires.items()
                 if sum(l.capacite for l in liens) >= max(par_client[paire[1],t] for t in d.periodes)}
    y = m.addVars(list(d.silos), vtype=GRB.BINARY, name="ouvrir")
    a = m.addVars(list(eligibles), vtype=GRB.BINARY, name="affecter")
    ouverture = gp.quicksum(s.ouverture * y[s.id] for s in d.silos.values())
    estimation = gp.quicksum(scenario.transport * tarif * sum(par_client[c,t] for t in d.periodes) * a[s,c]
                             for (s,c), tarif in eligibles.items())
    m.addConstr(ouverture <= d.budget * scenario.budget, "budget d’ouverture")
    if scenario.fermeture is not None:
        m.addConstr(y[scenario.fermeture] == 0, f"fermeture imposée : {scenario.fermeture}")
    for c in d.clients:
        choix = [a[s,c] for s in d.silos if (s,c) in eligibles]
        m.addConstr(gp.quicksum(choix) == 1, ("un silo par client" if choix else
                    "liaisons trop étroites pour la pointe du client") + f" : {c}")
    for s,c in eligibles:
        m.addConstr(a[s,c] <= y[s], f"affectation à un silo ouvert : {s}-{c}")
    if reserve:
        for s in d.silos:
            for t in d.periodes:
                m.addConstr(gp.quicksum(par_client[c,t] * a[s,c] for c in d.clients if (s,c) in eligibles)
                            <= d.silos[s].capacite * y[s], f"capacité des silos : {s} {t}")
    return y, a, ouverture, estimation


def bloc_production(m, d, silos, besoins):
    """besoins[s,p,t] : nombre dans la chaîne, expression linéaire dans le modèle conjoint."""
    cles = list(besoins)
    q = m.addVars(cles, name="produire")
    stock = m.addVars(cles, name="stocker")
    u = m.addVars(cles, vtype=GRB.BINARY, name="lancer")
    for s in silos:
        for i,t in enumerate(d.periodes):
            m.addConstr(q.sum(s,"*",t) <= d.silos[s].capacite, f"capacité de production : {s} {t}")
            m.addConstr(stock.sum(s,"*",t) <= d.silos[s].stockage, f"capacité de stockage : {s} {t}")
            for p in d.produits:
                precedent = stock[s,p,d.periodes[i-1]] if i else 0
                m.addConstr(stock[s,p,t] == precedent + q[s,p,t] - besoins[s,p,t], f"bilan de stock : {s} {p} {t}")
                m.addConstr(q[s,p,t] <= d.silos[s].capacite * u[s,p,t], f"lancement requis : {s} {p} {t}")
                if i == len(d.periodes)-1:
                    m.addConstr(stock[s,p,t] == 0, f"stock final nul : {s} {p}")
    cout = gp.quicksum((d.produits[p].fabrication + d.silos[s].surcout) * q[s,p,t]
                       + d.produits[p].stockage * stock[s,p,t] + d.produits[p].lancement * u[s,p,t]
                       for s,p,t in cles)
    return q, stock, u, cout


def bloc_melange(m, d, scenario, q):
    """q[s,p,t] : tonnes à fabriquer, fixées par la production ou encore variables."""
    b = m.addVars([(g,*cle) for g in d.bles for cle in q], name="broyer")
    for s,p,t in q:
        produit, grain = d.produits[p], gp.quicksum(b[g,s,p,t] for g in d.bles)
        m.addConstr(produit.rendement * grain == q[s,p,t], f"rendement de mouture : {s} {p} {t}")
        for libelle, champ, seuil, sens in (("protéines minimales", "proteines", produit.proteines_min, 1),
                                            ("humidité maximale", "humidite", produit.humidite_max, -1),
                                            ("vitrosité minimale", "vitrosite", produit.vitrosite_min, 1)):
            m.addConstr(gp.quicksum(sens * (getattr(ble, champ) - seuil) * b[g,s,p,t]
                                    for g,ble in d.bles.items()) >= 0, f"{libelle} : {s} {p} {t}")
    for g,ble in d.bles.items():
        for t in d.periodes:
            m.addConstr(b.sum(g,"*","*",t) <= ble.disponibilite, f"disponibilité du blé : {g} {t}")
    prix = {g: ble.prix * (scenario.importation if ble.origine == "Import" else 1) for g,ble in d.bles.items()}
    return b, prix, gp.quicksum(prix[g] * b[g,s,p,t] for g,s,p,t in b)


def bloc_distribution(m, d, scenario, a, demandes):
    """a[s,c] : 1 dans la chaîne pour les paires retenues, variable dans le modèle conjoint."""
    liens = {k:l for k,l in d.liaisons.items() if (l.silo, l.client) in a}
    x = m.addVars(list(liens), list(d.produits), list(d.periodes), name="flux")
    for k,lien in liens.items():
        for t in d.periodes:
            m.addConstr(x.sum(k,"*",t) <= lien.capacite, f"capacité de liaison : {k} {t}")
    for s,c in a:
        for p in d.produits:
            for t in d.periodes:
                m.addConstr(gp.quicksum(x[k,p,t] for k,l in liens.items() if (l.silo,l.client) == (s,c))
                            == demandes[c,p,t] * a[s,c], f"demande à livrer : {c} {p} {t}")
    return x, gp.quicksum(scenario.transport * liens[k].cout * x[k,p,t] for k,p,t in x)


# --- Lecture des solutions ------------------------------------------------------------

def lire_localisation(y, a):
    return tuple(s for s in y if y[s].X > 0.5), {c:s for s,c in a if a[s,c].X > 0.5}


def lire_production(d, q, stock, u, ouverts):
    lignes = []
    for s,p,t in q:
        if s in ouverts:
            i = d.periodes.index(t)
            precedent = stock[s,p,d.periodes[i-1]].X if i else 0
            lignes.append({"Silo":s, "Produit":p, "Période":t, "Production (t)":q[s,p,t].X,
                           "Stock final (t)":stock[s,p,t].X, "À livrer (t)":precedent + q[s,p,t].X - stock[s,p,t].X,
                           "Lancements":round(u[s,p,t].X)})
    return lignes


def lire_melange(b, prix):
    return [{"Blé":g, "Silo":s, "Produit":p, "Période":t, "Grain (t)":b[g,s,p,t].X,
             "Coût (TND)":prix[g] * b[g,s,p,t].X} for g,s,p,t in b if b[g,s,p,t].X > 1e-6]


def lire_distribution(d, scenario, x):
    return [{"Liaison":k, "Silo":d.liaisons[k].silo, "Client":d.liaisons[k].client, "Produit":p, "Période":t,
             "Tonnes":x[k,p,t].X, "Coût (TND)":scenario.transport * d.liaisons[k].cout * x[k,p,t].X}
            for k,p,t in x if x[k,p,t].X > 1e-6]


# --- Résolutions ----------------------------------------------------------------------

def environnement():
    env = gp.Env(empty=True)
    env.setParam("OutputFlag", 0)
    env.setParam("TimeLimit", 30)
    env.setParam("Threads", 1)
    env.setParam("MIPGap", 1e-6)  # les écarts chaîne/conjoint sont parfois inférieurs à 0,01 %
    env.setParam("DualReductions", 0)  # distingue « infaisable » de « non borné »
    env.start()
    return env


def ajuster(d, scenario):
    return {cle:valeur * scenario.demande for cle,valeur in d.demandes.items()}


def resoudre(d: Donnees, scenario: Scenario):
    """Chaîne : chaque étape est optimisée avec les décisions des étapes précédentes."""
    demandes = ajuster(d, scenario)
    with environnement() as env:
        with gp.Model("Localisation", env=env) as m:
            y, a, ouverture, estimation = bloc_localisation(m, d, scenario, demandes)
            optimiser(m, "Localisation", ouverture + estimation)
            ouverts, affectations = lire_localisation(y, a)
            couts = {"Ouverture": ouverture.getValue()}
        besoins = {(s,p,t): sum(demandes[c,p,t] for c in d.clients if affectations[c] == s)
                   for s in ouverts for p in d.produits for t in d.periodes}
        with gp.Model("Production", env=env) as m:
            q, stock, u, cout = bloc_production(m, d, ouverts, besoins)
            optimiser(m, "Production", cout)
            production = lire_production(d, q, stock, u, ouverts)
            quantites = {cle: max(0, q[cle].X) for cle in q}
            couts["Production"] = cout.getValue()
        with gp.Model("Mélange", env=env) as m:
            b, prix, cout = bloc_melange(m, d, scenario, quantites)
            optimiser(m, "Mélange", cout)
            melange = lire_melange(b, prix)
            couts["Matières"] = cout.getValue()
        with gp.Model("Distribution", env=env) as m:
            x, cout = bloc_distribution(m, d, scenario, {(s,c):1 for c,s in affectations.items()}, demandes)
            optimiser(m, "Distribution", cout)
            expeditions = lire_distribution(d, scenario, x)
            couts["Transport"] = cout.getValue()
    return Resultat(scenario, ouverts, affectations, production, melange, expeditions, couts, sum(demandes.values()))


def resoudre_conjoint(d: Donnees, scenario: Scenario):
    """Un seul PLM : toutes les décisions sont prises ensemble, l'optimum est global."""
    demandes = ajuster(d, scenario)
    with environnement() as env, gp.Model("Modèle conjoint", env=env) as m:
        y, a, ouverture, _ = bloc_localisation(m, d, scenario, demandes, reserve=False)
        besoins = {(s,p,t): gp.quicksum(demandes[c,p,t] * a[s,c] for c in d.clients if (s,c) in a)
                   for s in d.silos for p in d.produits for t in d.periodes}
        q, stock, u, fabrication = bloc_production(m, d, d.silos, besoins)
        b, prix, matieres = bloc_melange(m, d, scenario, q)
        x, transport = bloc_distribution(m, d, scenario, a, demandes)
        optimiser(m, "Modèle conjoint", ouverture + fabrication + matieres + transport)
        ouverts, affectations = lire_localisation(y, a)
        return Resultat(scenario, ouverts, affectations, lire_production(d, q, stock, u, ouverts),
                        lire_melange(b, prix), lire_distribution(d, scenario, x),
                        {"Ouverture":ouverture.getValue(), "Production":fabrication.getValue(),
                         "Matières":matieres.getValue(), "Transport":transport.getValue()}, sum(demandes.values()))


def scenarios_reference(d):
    premier = next(iter(d.silos))
    return [Scenario("Référence"), Scenario("Demande +20 %", demande=1.2),
            Scenario("Demande +20 %, budget +35 %", demande=1.2, budget=1.35),
            Scenario(f"Fermeture de {premier}", fermeture=premier),
            Scenario("Transport +30 %", transport=1.3),
            Scenario("Blé importé +40 %", importation=1.4)]
