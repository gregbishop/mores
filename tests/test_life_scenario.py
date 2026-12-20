"""Controlled personal lives are saved from ordinary, resumable simulation years."""
from dataclasses import replace
import json
from pathlib import Path
import tomllib

import pytest

from mores import checkpoint
from mores.engine import Simulation
from mores.narrative import NarrativeTracker
from mores.workshop_history import assert_equivalent,source_chain
from scripts.create_life_scenario import BudgetPause,_implementation,_proof,apply_profile,search
from .test_worldengine import imported_cfg


def configuration(tmp_path):
    source=tmp_path/'worlds/source';source.mkdir(parents=True)
    cfg,_,_=imported_cfg(source)
    return apply_profile(cfg,{'life':{'enabled':True},'history':{'census_every':5},'war':{'rate':0.}})


def test_unqualified_search_still_saves_best_real_replayable_world(tmp_path):
    cfg=configuration(tmp_path)
    result=search(tmp_path,cfg,tmp_path/'search',max_seeds=2,years=2,seconds=30)
    assert result['qualified'] is False and result['best_job_id']
    assert result['missing_criteria']
    directory=tmp_path/'worlds/workshop-runs'/result['best_job_id']
    sim,narrator,_=checkpoint.load(directory/'checkpoint.mores')
    replay=Simulation(sim.cfg);tracker=NarrativeTracker(sim.cfg);tracker.initial(replay)
    for _ in range(sim.year):tracker.observe(replay,replay.step())
    assert_equivalent(sim,narrator,replay,tracker)
    assert source_chain(tmp_path,result['best_job_id'])[0]['year']==2
    status=json.loads((directory/'status.json').read_text())
    assert status['controlled_scenario'] and status['label'].startswith('Controlled stress scenario')
    evidence=json.loads((directory/'scenario-evidence.json').read_text())
    assert not evidence['qualified'] and evidence['missing_criteria']
    again=search(tmp_path,cfg,tmp_path/'search',max_seeds=2,years=2,seconds=30,resume=True)
    assert again['best_job_id']==result['best_job_id'] and len(again['attempts'])==2


def test_interrupted_attempt_resumes_from_last_complete_generation(tmp_path,monkeypatch):
    cfg=configuration(tmp_path);original=Simulation.step
    def interrupt(sim):
        if sim.year==5:raise KeyboardInterrupt('controlled test interruption')
        return original(sim)
    monkeypatch.setattr(Simulation,'step',interrupt)
    with pytest.raises(KeyboardInterrupt):search(tmp_path,cfg,tmp_path/'search',max_seeds=1,years=6,seconds=30)
    pointer=json.loads((tmp_path/'search/seed-1/current.json').read_text())
    assert pointer['year']==5
    monkeypatch.setattr(Simulation,'step',original)
    result=search(tmp_path,cfg,tmp_path/'search',max_seeds=1,years=6,seconds=30,resume=True)
    assert result['attempts'][0]['year']==6
    sim,narrator,_=checkpoint.load(tmp_path/'worlds/workshop-runs'/result['best_job_id']/'checkpoint.mores')
    replay=Simulation(sim.cfg);tracker=NarrativeTracker(sim.cfg);tracker.initial(replay)
    for _ in range(6):tracker.observe(replay,replay.step())
    assert_equivalent(sim,narrator,replay,tracker)


@pytest.mark.parametrize('knob,value',[('max_seeds',9),('years',101),('seconds',301)])
def test_search_rejects_unbounded_requests_before_creating_outputs(tmp_path,knob,value):
    cfg=configuration(tmp_path)
    with pytest.raises(ValueError):search(tmp_path,cfg,tmp_path/'search',**{knob:value})
    assert not (tmp_path/'search').exists()


def test_profile_is_handeditable_valid_and_explicitly_stressed(tmp_path):
    cfg=configuration(tmp_path)
    profile=tomllib.loads((Path(__file__).parents[1]/'config/scenarios/controlled-personal-lives.toml').read_text())
    changed=apply_profile(cfg,profile)
    assert changed.life.enabled and changed.life.obligations_enabled and changed.life.construction_enabled
    assert changed.population.initial_settlements*changed.population.initial_agents_per_settlement<=200
    assert changed.history.enabled is False and changed.life.loan_term<10


def test_rare_criterion_requires_its_actual_earlier_narrative_source():
    source={'year':1,'type':'grain_loan','detail':{'key':'life:1:0:grain_loan:0'}}
    default={'year':1,'type':'debt_defaulted','settlement':0,'other':1,
        'detail':{'key':'life:1:0:debt_defaulted:1','links':[{'source_key':source['detail']['key']}]}}
    journal=[{'life':[default]}]
    assert 'debt_defaulted' in _proof(journal,[source,default])['facts']
    with pytest.raises(ValueError):_proof(journal,[default,source])


def test_resume_cannot_extend_budget_or_change_stress_conditions(tmp_path):
    cfg=configuration(tmp_path)
    search(tmp_path,cfg,tmp_path/'search',max_seeds=1,years=1,seconds=10)
    with pytest.raises(ValueError):search(tmp_path,cfg,tmp_path/'search',max_seeds=2,years=1,seconds=10,resume=True)
    changed=replace(cfg,life=replace(cfg.life,loan_term=2))
    with pytest.raises(ValueError):search(tmp_path,changed,tmp_path/'search',max_seeds=1,years=1,seconds=10,resume=True)


def test_exhausted_resume_publishes_last_durable_candidate_without_more_steps(tmp_path,monkeypatch):
    cfg=configuration(tmp_path);original=Simulation.step
    def interrupt(sim):
        if sim.year==5:raise KeyboardInterrupt
        return original(sim)
    monkeypatch.setattr(Simulation,'step',interrupt)
    with pytest.raises(KeyboardInterrupt):search(tmp_path,cfg,tmp_path/'search',max_seeds=1,years=6,seconds=30)
    path=tmp_path/'search/attempts.json';saved=json.loads(path.read_text())
    saved.update(elapsed_seconds=0.,reserved_seconds=30.);path.write_text(json.dumps(saved))
    def forbidden(sim):pytest.fail('Exhausted resume must not simulate another year')
    monkeypatch.setattr(Simulation,'step',forbidden)
    result=search(tmp_path,cfg,tmp_path/'search',max_seeds=1,years=6,seconds=30,resume=True)
    assert result['best_job_id'] and result['complete']
    sim,_,_=checkpoint.load(tmp_path/'worlds/workshop-runs'/result['best_job_id']/'checkpoint.mores')
    assert sim.year==5


def test_budget_pause_after_actual_mutation_restores_exact_previous_generation(tmp_path,monkeypatch):
    cfg=configuration(tmp_path);original=Simulation.step
    def interrupt(sim):
        events=original(sim)
        if sim.year==6:raise BudgetPause('The sixth year changed state before interruption')
        return events
    monkeypatch.setattr(Simulation,'step',interrupt)
    result=search(tmp_path,cfg,tmp_path/'search',max_seeds=1,years=8,seconds=30)
    pointer=json.loads((tmp_path/'search/seed-1/current.json').read_text())
    durable,narrator,_=checkpoint.load(tmp_path/'search/seed-1'/pointer['generation']/'checkpoint.mores')
    published,actual,_=checkpoint.load(tmp_path/'worlds/workshop-runs'/result['best_job_id']/'checkpoint.mores')
    assert published.year==durable.year==5
    assert_equivalent(published,actual,durable,narrator)


def test_scenario_pins_tick_recording_and_policy_dependencies():
    assert {'mores/ruins.py','mores/disease.py','mores/traits.py','mores/variants.py',
            'mores/life_narrative.py','mores/state.py','mores/stats.py','mores/place_names.py',
            'scripts/create_life_scenario.py','config/scenarios/controlled-personal-lives.toml'}<=set(_implementation())


def test_older_dated_source_still_must_precede_the_recorded_consequence():
    source={'year':1,'type':'grain_loan','detail':{'key':'life:1:0:grain_loan:0'}}
    default={'year':2,'type':'debt_defaulted','settlement':0,'other':1,
        'detail':{'key':'life:2:0:debt_defaulted:1','links':[{'source_key':source['detail']['key']}]}}
    with pytest.raises(ValueError):_proof([{'life':[default]}],[default,source])
