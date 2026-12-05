"""Local SSH transport. Credentials stay in ignored .env.stage5-ssh, never argv."""
import argparse
import json
from pathlib import Path
import paramiko

ROOT=Path(__file__).resolve().parents[1]


def connect():
    values=dict(line.split('=',1) for line in (ROOT/'.env.stage5-ssh').read_text(encoding='utf-8-sig').splitlines() if '=' in line)
    client=paramiko.SSHClient()
    client.load_host_keys(str(Path.home()/'.ssh/known_hosts'))
    client.set_missing_host_key_policy(paramiko.RejectPolicy())
    try:
        client.connect(values['SSH_HOST'],port=int(values['SSH_PORT']),username=values['SSH_USER'],
            password=values['SSH_PASSWORD'],look_for_keys=False,allow_agent=False,timeout=15,auth_timeout=20,banner_timeout=15)
    except Exception as exc:
        raise RuntimeError(type(exc).__name__+' (credential detail suppressed)') from None
    return client


def main():
    p=argparse.ArgumentParser();p.add_argument('action',choices=('exec','put','get'));p.add_argument('source');p.add_argument('target',nargs='?');p.add_argument('--timeout',type=int,default=60)
    a=p.parse_args();client=connect()
    try:
        if a.action=='exec':
            command=Path(a.source).read_text(encoding='utf8')
            _,stdout,stderr=client.exec_command(command,timeout=a.timeout)
            out=stdout.read().decode('utf8',errors='replace');err=stderr.read().decode('utf8',errors='replace')
            print(json.dumps(dict(stdout=out,stderr=err,exit_code=stdout.channel.recv_exit_status()),ensure_ascii=True))
        else:
            with client.open_sftp() as sftp:
                if a.action=='put':sftp.put(a.source,a.target)
                else:sftp.get(a.source,a.target)
            print(json.dumps(dict(status='transferred',action=a.action)))
    finally:client.close()


if __name__=='__main__':main()
