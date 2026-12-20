from mores.flavor import FlavorPass, profile_fit, leaked_words, MAX_NAME_LENGTH
from mores.config import FlavorCfg


def bare_pass():
    p=object.__new__(FlavorPass);p._used=set();p._taken={};p.f=FlavorCfg()
    p._forbidden_words=lambda:set()
    return p


def test_exhausted_model_names_get_short_unique_names_in_the_recorded_voice():
    phon={'consonants':['k','t','p','m','n','r','s','z'],'vowels':['a','e','i'],
          'syllable_shapes':['CV','CVC'],'avoided_sounds':['b','d'],'favoured_sounds':['k','t','a']}
    a,b=bare_pass(),bare_pass()
    a._used.update('used'+str(i) for i in range(17000));b._used.update(a._used)
    names=[a._fallback_new_name(phon,f'imposed:{i}:100',0) for i in range(300)]
    assert all(names) and len(set(names))==300
    assert all(len(n)<=MAX_NAME_LENGTH and profile_fit(n,phon).obedient for n in names)
    assert names==[b._fallback_new_name(phon,f'imposed:{i}:100',0) for i in range(300)]


def test_an_unbuildable_voice_is_reported_without_an_invented_alphabet():
    assert bare_pass()._fallback_new_name({'consonants':['k'],'vowels':[]},'imposed:1:2',0) is None
