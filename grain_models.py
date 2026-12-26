"""Chaîne de résolution PLNE → PLM → PL avec gurobipy."""
from dataclasses import dataclass
import gurobipy as gp
from gurobipy import GRB

from grain_data import Donnees


@dataclass(frozen=True)
class Scenario:
    nom: str
    demande: float = 1.0
    transport: float = 1.0
    fermeture: str | None = None


@dataclass
class Resultat:
    scenario: Scenario
    ouverts: tuple
    affectations: dict
    production: list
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


def optimiser(modele, etape, detail):
    modele.optimize()
    if modele.Status != GRB.OPTIMAL:
        statuts = {GRB.INFEASIBLE: "Infaisable", GRB.TIME_LIMIT: "Temps limite",
                   GRB.UNBOUNDED: "Non borné", GRB.INF_OR_UNBD: "Infaisable ou non borné"}
        raise EchecOptimisation(etape, statuts.get(modele.Status, f"Statut Gurobi {modele.Status}"), detail)


def localiser(env, d, scenario, demandes):
    par_client = {(c,t): sum(demandes[c,p,t] for p in d.produits) for c in d.clients for t in d.periodes}
    paires = {}
    for lien in d.liaisons.values():
        paires.setdefault((lien.silo, lien.client), []).append(lien)
    eligibles = {paire: min(l.cout for l in liens) for paire, liens in paires.items()
                 if sum(l.capacite for l in liens) >= max(par_client[paire[1],t] for t in d.periodes)}
    with gp.Model("Localisation", env=env) as m:
        y = m.addVars(list(d.silos), vtype=GRB.BINARY, name="ouvrir")
        a = m.addVars(list(eligibles), vtype=GRB.BINARY, name="affecter")
        ouverture = gp.quicksum(s.ouverture * y[s.id] for s in d.silos.values())
        m.setObjective(ouverture + gp.quicksum(
            scenario.transport * tarif * sum(par_client[c,t] for t in d.periodes) * a[s,c]
            for (s,c), tarif in eligibles.items()))
        m.addConstr(ouverture <= d.budget)
        if scenario.fermeture is not None:
            m.addConstr(y[scenario.fermeture] == 0)
        for c in d.clients:
            m.addConstr(a.sum("*",c) == 1)
        for s,c in eligibles:
            m.addConstr(a[s,c] <= y[s])
        for s in d.silos:
            for t in d.periodes:
                m.addConstr(gp.quicksum(par_client[c,t] * a[s,c] for c in d.clients if (s,c) in eligibles)
                            <= d.silos[s].capacite * y[s])
        optimiser(m, "Localisation", "Vérifier le budget, les sites disponibles et les capacités.")
        ouverts = tuple(s for s in d.silos if y[s].X > 0.5)
        affectations = {c:s for s,c in eligibles if a[s,c].X > 0.5}
        return ouverts, affectations, ouverture.getValue()


def planifier(env, d, ouverts, affectations, demandes):
    besoins = {(s,p,t): sum(demandes[c,p,t] for c in d.clients if affectations[c] == s)
               for s in ouverts for p in d.produits for t in d.periodes}
    with gp.Model("Production", env=env) as m:
        q = m.addVars(list(besoins), name="produire")
        stock = m.addVars(list(besoins), name="stocker")
        u = m.addVars(list(besoins), vtype=GRB.BINARY, name="lancer")
        m.setObjective(gp.quicksum(
            (d.produits[p].fabrication + d.silos[s].surcout) * q[s,p,t]
            + d.produits[p].stockage * stock[s,p,t] + d.produits[p].lancement * u[s,p,t]
            for s,p,t in besoins))
        for s in ouverts:
            for i,t in enumerate(d.periodes):
                m.addConstr(q.sum(s,"*",t) <= d.silos[s].capacite)
                m.addConstr(stock.sum(s,"*",t) <= d.silos[s].stockage)
                for p in d.produits:
                    precedent = stock[s,p,d.periodes[i-1]] if i else 0
                    m.addConstr(stock[s,p,t] == precedent + q[s,p,t] - besoins[s,p,t])
                    m.addConstr(q[s,p,t] <= d.silos[s].capacite * u[s,p,t])
                    if i == len(d.periodes)-1:
                        m.addConstr(stock[s,p,t] == 0)
        optimiser(m, "Production", "Vérifier les capacités et le bilan par produit.")
        sortie = {(s,p,t): (stock[s,p,d.periodes[i-1]].X if i else 0) + q[s,p,t].X - stock[s,p,t].X
                  for s in ouverts for p in d.produits for i,t in enumerate(d.periodes)}
        lignes = [{"Silo":s, "Produit":p, "Période":t, "Production (t)":q[s,p,t].X,
                   "Stock final (t)":stock[s,p,t].X, "À livrer (t)":sortie[s,p,t],
                   "Lancements":round(u[s,p,t].X)} for s,p,t in besoins]
        return lignes, sortie, m.ObjVal


def distribuer(env, d, scenario, affectations, demandes, sortie):
    liens = {k:l for k,l in d.liaisons.items() if affectations[l.client] == l.silo}
    par_client = {c:[k for k,l in liens.items() if l.client == c] for c in d.clients}
    par_silo = {s:[k for k,l in liens.items() if l.silo == s] for s in d.silos}
    with gp.Model("Distribution", env=env) as m:
        x = m.addVars(list(liens), list(d.produits), list(d.periodes), name="flux")
        m.setObjective(gp.quicksum(scenario.transport * liens[k].cout * x[k,p,t] for k,p,t in x))
        for k,lien in liens.items():
            for t in d.periodes:
                m.addConstr(x.sum(k,"*",t) <= lien.capacite)
        for (c,p,t), besoin in demandes.items():
            m.addConstr(gp.quicksum(x[k,p,t] for k in par_client[c]) == besoin)
        for (s,p,t), disponible in sortie.items():
            m.addConstr(gp.quicksum(x[k,p,t] for k in par_silo[s]) <= max(0, disponible))
        optimiser(m, "Distribution", "Vérifier les liaisons, leurs capacités et les quantités libérées.")
        lignes = [{"Liaison":k, "Silo":liens[k].silo, "Client":liens[k].client, "Produit":p,
                   "Période":t, "Tonnes":x[k,p,t].X,
                   "Coût (TND)":scenario.transport * liens[k].cout * x[k,p,t].X}
                  for k,p,t in x if x[k,p,t].X > 1e-8]
        return lignes, m.ObjVal


def resoudre(d: Donnees, scenario: Scenario):
    demandes = {cle:valeur * scenario.demande for cle,valeur in d.demandes.items()}
    with gp.Env(empty=True) as env:
        env.setParam("OutputFlag", 0)
        env.setParam("TimeLimit", 30)
        env.setParam("Threads", 1)
        env.start()
        ouverts, affectations, cout_ouverture = localiser(env,d,scenario,demandes)
        production, sortie, cout_production = planifier(env,d,ouverts,affectations,demandes)
        expeditions, cout_transport = distribuer(env,d,scenario,affectations,demandes,sortie)
    return Resultat(scenario, ouverts, affectations, production, expeditions,
                    {"Ouverture":cout_ouverture, "Production":cout_production, "Transport":cout_transport},
                    sum(demandes.values()))


def scenarios_reference(d):
    return [Scenario("Référence"), Scenario("Demande +20 %", demande=1.2),
            Scenario(f"Fermeture de {next(iter(d.silos))}", fermeture=next(iter(d.silos))),
            Scenario("Transport +30 %", transport=1.3)]
