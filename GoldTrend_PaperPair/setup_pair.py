"""Windows installer for a separate paper environment. No user credentials required."""
import csv, os, sys, json, shutil, subprocess, tempfile, time, traceback, hashlib
from pathlib import Path
from datetime import datetime,timedelta,timezone
from xml.etree import ElementTree as ET
SRC=Path(__file__).resolve().parent
NAME='GoldTrend-PaperPair-Standalone'
DEST=Path(os.environ['LOCALAPPDATA']) / NAME
ARGS='-B runner.py update'
CN=timezone(timedelta(hours=8))
def ensure(ok,msg):
    if not ok:raise RuntimeError(msg)
def xml_task(exe,where,sid,start):
    root=ET.Element('Task',version='1.3',xmlns='http://schemas.microsoft.com/windows/2004/02/mit/task')
    def child(obj,key,val=None,**kw):
        x=ET.SubElement(obj,key,kw);x.text=val;return x
    meta=child(root,'RegistrationInfo')
    child(meta,'Description','GoldTrend V5.8 / V6.4 B | paper only | 18:45 China Standard Time')
    trigger=child(child(root,'Triggers'),'CalendarTrigger')
    child(trigger,'StartBoundary',start)
    child(child(trigger,'ScheduleByDay'),'DaysInterval','1')
    p=child(child(root,'Principals'),'Principal',id='Author')
    child(p,'UserId',sid);child(p,'LogonType','InteractiveToken');child(p,'RunLevel','LeastPrivilege')
    cfg=child(root,'Settings')
    for name,val in [('MultipleInstancesPolicy','IgnoreNew'),('DisallowStartIfOnBatteries','false'),
                     ('StopIfGoingOnBatteries','false'),('StartWhenAvailable','true'),('Enabled','true'),
                     ('WakeToRun','true'),('ExecutionTimeLimit','PT20M')]:
        child(cfg,name,val)
    retry=child(cfg,'RestartOnFailure')
    child(retry,'Interval','PT30M');child(retry,'Count','2')
    act=child(child(root,'Actions',Context='Author'),'Exec')
    child(act,'Command',str(exe));child(act,'Arguments',ARGS);child(act,'WorkingDirectory',str(where))
    return ET.tostring(root,encoding='utf-16',xml_declaration=True)
def inspect_task():
    command="""$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false)
$t=Get-ScheduledTask -TaskPath '\\' | Where-Object { $_.TaskName -eq '__TASK_NAME__' }
if($null -eq $t){'null';exit 0}
$i=$t | Get-ScheduledTaskInfo
[pscustomobject]@{Task=$t.TaskName;State=$t.State.ToString();Enabled=$t.Settings.Enabled;
Wake=$t.Settings.WakeToRun;CatchUp=$t.Settings.StartWhenAvailable;Retries=$t.Settings.RestartCount;
Count=@($t.Actions).Count;Exe=$t.Actions[0].Execute;Folder=$t.Actions[0].WorkingDirectory;Args=$t.Actions[0].Arguments;
Start=$t.Triggers[0].StartBoundary;Every=$t.Triggers[0].DaysInterval;Result=$i.LastTaskResult;
Next=$i.NextRunTime.ToString('s');Last=$i.LastRunTime.ToString('s')} | ConvertTo-Json -Compress""".replace("__TASK_NAME__", NAME)
    x=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',command],capture_output=True,timeout=45)
    ensure(x.returncode==0,'计划任务查询失败 '+x.stderr.decode('utf8','replace')[:350])
    return json.loads(x.stdout.decode('utf-8-sig').strip())
def verify_task(t):
    ensure(t and t['Count']==1 and Path(t['Folder'])==DEST/'app' and t['Args']==ARGS and
           Path(t['Exe']).is_file() and Path(t['Exe']).name.lower() in ['pythonw.exe','python.exe'],
           '任务缺失或同名任务配置不同，未覆盖')
    ensure(t['Enabled'] and t['Wake'] and t['CatchUp'] and t['Every']==1 and t['Retries']==2,
           '请核对任务启用、唤醒、补跑和重试设置')
    ensure(datetime.fromisoformat(t['Next']).astimezone(CN).strftime('%H:%M')=='18:45','请核对任务下次执行时刻及系统时区')
def register():
    exe=Path(sys.executable).with_name('pythonw.exe')
    if not exe.exists():exe=Path(sys.executable)
    raw=subprocess.check_output(['whoami.exe','/user','/fo','csv','/nh'],timeout=20)
    sid=next(csv.reader([raw.decode('ascii','replace').strip()]))[-1]
    ensure(sid.startswith('S-1-'),'无法读取当前用户标识')
    start=datetime.now(CN).replace(hour=18,minute=45,second=0,microsecond=0)
    if start<=datetime.now(CN):start+=timedelta(days=1)
    with tempfile.TemporaryDirectory() as tmp:
        f=Path(tmp)/'task.xml'; f.write_bytes(xml_task(exe,DEST/'app',sid,start.isoformat()))
        subprocess.run(['schtasks.exe','/Create','/TN',NAME,'/XML',str(f)],check=True,timeout=40,stdin=subprocess.DEVNULL)
def filelist():
    paths=json.loads((SRC/'files.json').read_text(encoding='utf-8'))
    for rel,expected in paths.items():
        path=SRC/rel
        ensure(path.resolve().is_relative_to(SRC) and hashlib.sha256(path.read_bytes()).hexdigest()==expected,'文件不完整，请重新解压 '+rel)
    return list(paths)+['files.json']
def install():
    paths=filelist()
    old=inspect_task()
    if old:
        ensure((DEST/'app'/'runner.py').exists(),'原任务文件丢失，请检查安装路径')
        verify_task(old)
    if DEST.exists():
        ensure((DEST/'data').resolve().is_relative_to(DEST.resolve()),'数据目录不能指向外部账户')
        ensure(DEST.resolve()==DEST.absolute(),'安装目录不可重定向')
        for f in paths:
            dest=DEST/f
            ensure(dest.resolve().is_relative_to(DEST.resolve()) and (not dest.exists() or dest.read_bytes()==(SRC/f).read_bytes()),'已有不同文件，拒绝覆盖 '+str(dest))
    else:
        ensure(not old,'发现旧任务但账本目录缺失，先核对备份')
    if old and (DEST/'data'/'initialized').exists():ensure((DEST/'data'/'paper_pair.sqlite').exists(),'已注册任务的账本缺失，先恢复备份')
    DEST.mkdir(exist_ok=True,parents=True)
    for f in paths:
        dest=DEST/f
        if not dest.exists():
            dest.parent.mkdir(exist_ok=True,parents=True)
            shutil.copy2(SRC/f,dest)
    subprocess.run([sys.executable,'-B','selfcheck.py'],cwd=DEST/'app',check=True,timeout=45)
    if not old:
        print('Registering separate task:', NAME)
        register()
    task=inspect_task();verify_task(task)
    print('已核对每日任务。立即通过任务计划程序进行首次运行，通常需要数秒，补行情可能需要数分钟。')
    health=DEST/'data'/'health.json'
    before=health.stat().st_mtime_ns if health.exists() else -1
    subprocess.run(['schtasks.exe','/Run','/TN',NAME],check=True,timeout=30)
    for attempt in range(260):
        time.sleep(2)
        if health.exists() and health.stat().st_mtime_ns!=before:
            task=inspect_task()
            if task['State']=='Running':continue
            break
        if attempt in (8,30,90):
            task=inspect_task()
            if task['State'] not in ('Running','Queued') and task['Result']!=0:break
    task=inspect_task()
    result=json.loads(health.read_text(encoding='utf8')) if health.exists() else {}
    receipt=dict(task=task,health=result,checked=datetime.now(CN).isoformat())
    (DEST/'installation.json').write_text(json.dumps(receipt,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(receipt,ensure_ascii=False,indent=1))
    ensure(result.get('state')=='OK' and health.stat().st_mtime_ns!=before and task['Result']==0 and task['State']!='Running',
           '任务已登记，首次结算未通过。请查看 installation.json 及 data 下的 daily.log。修复后可重跑安装。')
    f=DEST/'data'/'comparison.html'
    ensure(f.exists(),'未找到对比报表')
    print('安装验证通过。下次运行（系统本地时间）',task['Next'],'。再次安装不会重置账户。')
    os.startfile(str(f))
def main():
    ensure(os.name=='nt' and sys.version_info>=(3,10),'需要 Windows 10/11 和 Python 3.10 或以上。')
    if len(sys.argv) != 2:
        raise SystemExit('Usage: setup_pair.py install|refresh|report|check')
    cmd=sys.argv[1]
    if cmd=='install':install()
    elif cmd in ('refresh','report'):
        ensure((DEST/'data'/'paper_pair.sqlite').is_file(),'请先安装并检查账本。')
        subprocess.run([sys.executable,'-B','runner.py','status' if cmd=='report' else 'update'],cwd=DEST/'app',check=True)
        print(json.dumps(inspect_task(),ensure_ascii=False))
        os.startfile(str(DEST/'data'/'comparison.html'))
    elif cmd=='check':
        t=inspect_task()
        print(json.dumps(t,ensure_ascii=False,indent=2))
        h=DEST/'data'/'health.json'
        if h.is_file(): print(h.read_text(encoding='utf8'))
        verify_task(t)
    else:raise ValueError(cmd)
if __name__=='__main__':
    try:main()
    except Exception:
        traceback.print_exc()
        print('未确认执行成功。请保留窗口中的报错信息，勿删除已有账本。')
        sys.exit(1)
