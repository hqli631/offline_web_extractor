"""Same v8 scoring, representative-feedback-only best-rule preservation."""
from copy import deepcopy
from tools import realweb8_protocol as prior
from tools import realweb5_common as common

def rank(q):
    return (-q['severe_rate'],q['score100'],q['coverage_rate'])

class Episode(prior.Episode):
    def __init__(self,task,initial=None):
        super().__init__(task,initial);self.verified=None;self.rollbacks=0
    def step(self,a,tokens=0):
        super().step(a,tokens)
        row=self.trace[-1]
        if a['action']!='run_rule' or a['params'].get('tool')!='execute_reference' or row['error']:return
        q=row['tool_observation'];saved=self.verified
        if saved and rank(q)<rank(saved['quality']):
            attempted=deepcopy(q);self.rollbacks+=1
            self.state.update(rule=deepcopy(saved['rule']),execution=deepcopy(saved['execution']),feedback=None,validation=None)
            row['tool_observation']=dict(deepcopy(saved['quality']),rollback=True,
                attempted_reference_quality=attempted,restored_rule=deepcopy(saved['rule']))
        else:
            self.verified=dict(rule=deepcopy(self.state['rule']),execution=deepcopy(self.state['execution']),quality=deepcopy(q))
    def result(self):
        r=super().result();r['rule_rollbacks']=self.rollbacks;return r

def configure(root):
    w=prior.configure(root);w.Episode=Episode;common.Episode=Episode
    return w
