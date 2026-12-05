"""Visible executed-reference failure memory, identical actions/quality/step accounting."""
from copy import deepcopy
from tools import realweb10_protocol as previous
from tools import realweb5_common as common
from tools import realweb11_plan as teacher
from tools.realweb4_env import rulekey
_menu=common.menu
_prompt=common.prompt

def menu(state):
    visible=deepcopy(state);visible.pop('search_memory',None)
    return _menu(visible)

class Episode(previous.Episode):
    def __init__(self,task,initial=None):
        super().__init__(task,initial);self.history=[]
    def step(self,a,tokens=0):
        before=deepcopy(self.state);super().step(a,tokens);row=self.trace[-1]
        if a['action']=='run_rule' and a['params'].get('tool')=='execute_reference' and not row['error']:
            obs=row['tool_observation'];attempt=obs.get('attempted_reference_quality',obs)
            dims=attempt['dimensions'];prior=self.history[-1]['dimensions'] if self.history else None
            describe=lambda r:dict(candidate_index=self.state['candidates'].index(r)) if r in self.state['candidates'] else r
            self.history.append(dict(attempted_rule=describe(before['rule']),dimensions={k:round(v,4) for k,v in dims.items()},
                defects=[k for k,v in dims.items() if v<.9],
                change={k:round(v-prior.get(k,v),4) for k,v in dims.items()} if prior else {},
                rolled_back=bool(obs.get('rollback')),rollback_reason='executed representative quality worsened' if obs.get('rollback') else None,
                restored_rule=describe(obs['restored_rule']) if obs.get('restored_rule') else None))
        if self.history:
            self.state['search_memory']=dict(recent_attempts=deepcopy(self.history[-3:]),
                remaining_candidate_indices=[i for i,r in enumerate(self.state['candidates']) if rulekey(r) not in self.state['tried']],
                source='past executed representative feedback only')

def configure(root):
    w=previous.configure(root);w.Episode=Episode;common.Episode=Episode
    w.menu=menu;teacher.menu=menu
    # Policy.encode uses the worker prompt binding; no metadata/silver is added.
    w.prompt=_prompt
    return w
