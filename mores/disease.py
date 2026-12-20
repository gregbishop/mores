"""Optional, deterministic susceptible/infected/recovered process.

A year is one transmission interval. New cases cannot transmit until the next
interval. Fatality is decided once at the end of an infection; immunity expires.
This is a cultural-world mechanism, not an epidemiological forecast.
"""
import numpy as np


def advance(sim):
    cfg=sim.cfg.disease
    if not cfg.enabled:
        return
    rng=sim._disease_rng
    living=sim.pop.living()
    if not living.size:
        for s, episode in sim._outbreaks.items():
            sim.events.disease.append({"type":"epidemic_ended","year":sim.year,"settlement":s,**episode})
        sim._infections.clear();sim._immunity.clear();sim._outbreaks.clear()
        return
    sim._infections={i:end for i,end in sim._infections.items() if sim.pop.alive[i]}
    sim._immunity={i:end for i,end in sim._immunity.items() if sim.pop.alive[i] and end>sim.year}
    counts=sim.settlement_counts()
    ended=[i for i,end in sim._infections.items() if end<=sim.year]
    deaths=np.zeros(sim.st.n,dtype=int)
    recovered=np.zeros(sim.st.n,dtype=int)
    if ended:
        ended=np.array(ended,dtype=np.int64)
        fatal=rng.random(ended.size)<cfg.mortality
        for i in ended: sim._infections.pop(int(i))
        for i in ended[~fatal]: sim._immunity[int(i)]=sim.year+cfg.immunity_years
        np.add.at(recovered,sim.pop.settlement[ended[~fatal]],1)
        if fatal.any():
            dead=ended[fatal]
            np.add.at(deaths,sim.pop.settlement[dead],1)
            sim._record_deaths(dead)
    infectious=np.bincount([int(sim.pop.settlement[i]) for i in sim._infections],minlength=sim.st.n)
    prevalence=infectious/np.maximum(counts,1)
    pressure=cfg.transmission*prevalence
    table,number=sim._contact
    for s in sim.st.living():
        if number[s]:
            neighbours=table[s,:number[s]]
            weights=(1/sim._contact_costs[s,:number[s]]) if sim.cfg.trade.enabled else np.ones(number[s])
            pressure[s]+=cfg.foreign_transmission*float(np.average(prevalence[neighbours],weights=weights))
    candidates=np.array([int(i) for i in living if sim.pop.alive[i] and i not in sim._infections and i not in sim._immunity],dtype=np.int64)
    new=set()
    if candidates.size:
        homes=sim.pop.settlement[candidates]
        new.update(candidates[rng.random(candidates.size)<-np.expm1(-pressure[homes])].tolist())
        for s in sim.st.living():
            if cfg.spillover_rate and rng.random()<cfg.spillover_rate:
                available=candidates[homes==s]
                if available.size: new.add(int(rng.choice(available)))
        if not sim._disease_seeded:
            size=min(cfg.initial_cases,candidates.size)
            if size: new.update(rng.choice(candidates,size=size,replace=False).tolist())
    sim._disease_seeded=True
    for i in sorted(new): sim._infections[i]=sim.year+cfg.duration
    cases=np.bincount([int(sim.pop.settlement[i]) for i in sim._infections],minlength=sim.st.n)
    additions=np.bincount([int(sim.pop.settlement[i]) for i in new],minlength=sim.st.n)
    for s in range(sim.st.n):
        if cases[s] and s not in sim._outbreaks:
            sim._outbreaks[s]={"since":sim.year,"cases":int(infectious[s]),"deaths":0,"recovered":0}
            sim.events.disease.append({"type":"outbreak","year":sim.year,"settlement":s,"cases":int(cases[s])})
        episode=sim._outbreaks.get(s)
        if episode is not None:
            episode['cases']+=int(additions[s]);episode['deaths']+=int(deaths[s]);episode['recovered']+=int(recovered[s])
            if not cases[s]:
                sim.events.disease.append({"type":"epidemic_ended","year":sim.year,"settlement":s,**episode})
                del sim._outbreaks[s]
        if deaths[s]:
            sim.events.disease.append({"type":"disease_deaths","year":sim.year,"settlement":s,"deaths":int(deaths[s])})
    sim._cull_empty_settlements()


def health(sim, settlement):
    if not sim.cfg.disease.enabled: return None
    return {"infected":int(sum(sim.pop.alive[i] and sim.pop.settlement[i]==settlement for i in sim._infections)),
            "immune":int(sum(sim.pop.alive[i] and sim.pop.settlement[i]==settlement and end>sim.year for i,end in sim._immunity.items()))}
