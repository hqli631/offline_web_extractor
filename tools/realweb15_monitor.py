"""Compact progress monitor; no mutations to training or labels."""
import json,time
from pathlib import Path
from tools.stage5_ssh import connect
from tools.realweb_remote import command
ROOT=Path(__file__).resolve().parents[1];OUT=ROOT/'outputs/realweb_training.v15'
def main():
    while True:
        c=None
        try:
            c=connect();r=command(c,"find /root/project3-realweb-v15/run15 -name complete.json | wc -l; tail -n 1 /root/project3-realweb-v15/training.log | cut -c 1-550; nvidia-smi --query-gpu=memory.used,utilization.gpu --format=csv,noheader",20)
            print(json.dumps(dict(remote=r['stdout'].strip(),api=json.loads((OUT/'teacher/ledger.json').read_bytes())['known_cost_cny']),ensure_ascii=False),flush=True)
            with c.open_sftp() as s:
                try:
                    result=json.loads(s.open('/root/project3-realweb-v15/run15/results.json').read());print('TRAINING_ENDED',result['completed'],flush=True);return
                except FileNotFoundError:pass
        except Exception as e:print(type(e).__name__,flush=True)
        finally:
            if c:c.close()
        time.sleep(45)
if __name__=='__main__':main()
