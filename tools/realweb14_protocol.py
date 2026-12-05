"""Original policy everywhere except a narrowly routed, visible repair summary."""
from copy import deepcopy
from tools import realweb13_protocol as memory
from tools import realweb5_common as common
from tools.realweb12_repair_policy import branch_for
original_prompt=common.prompt

def stripped(state):
    s=deepcopy(state);s.pop('search_memory',None);return s

def repair_prompt(state,opts):
    s=stripped(state)
    history=state.get('search_memory',{}).get('recent_attempts',[])
    s['repair_context']=dict(recent_attempts=history[-2:],
        candidate_changes=[dict(candidate_index=i,container_changed=r['container_xpath']!=s['rule']['container_xpath'],
            exclusions_added=len(set(r['exclude_xpaths'])-set(s['rule']['exclude_xpaths'])),
            exclusions_removed=len(set(s['rule']['exclude_xpaths'])-set(r['exclude_xpaths']))) for i,r in enumerate(s['candidates'])],
        source='visible rule differences and past executed representative feedback only')
    return original_prompt(s,opts)

def configure(root):
    w=memory.configure(root)
    # Old branch sees exactly its old prompt, even though Episode records history.
    w.prompt=lambda state,opts:original_prompt(stripped(state),opts)
    return w

def repair_state(state,opts):return branch_for(state,opts)=='repair'

def acceptable(q,b):
    return (q['success'] and q['score100']>=b['score100']-.25
        and q['severe_rate']<=b['severe_rate']+1e-12)
