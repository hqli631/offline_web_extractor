"""Resume the user's paused existing experiment without redoing completed clusters."""
from tools.stage5_ssh import connect
from tools.realweb_remote import command
def main():
    c=connect()
    try:
        print(command(c,"pkill -CONT -f '^timeout 36000 /data/project3-stage5/venv/bin/python -u -m tools.realweb15_runtime$'; pkill -CONT -f '^/data/project3-stage5/venv/bin/python -u -m tools.realweb15_runtime$'; ps -eo pid,stat,args | grep '[p]ython -u -m tools.realweb15_runtime'; find /root/project3-realweb-v15/run15 -name complete.json | wc -l",20))
    finally:c.close()
if __name__=='__main__':main()
