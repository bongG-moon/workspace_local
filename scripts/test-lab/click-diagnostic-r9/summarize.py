"""Summarize observation coverage; never infer physical click loss from absent hooks."""
import argparse
from collections import Counter
import json
from pathlib import Path

def summarize(path):
    native=Counter(); web=Counter(); pids=Counter(); health=[]; targets=[]; raw=Counter(); malformed=0; identity=None
    with Path(path).open(encoding='utf-8-sig') as stream:
        for line in stream:
            try: row=json.loads(line)['data']
            except (ValueError,KeyError): malformed+=1;continue
            kind=row.get('kind')
            if kind=='start': identity=row
            elif kind=='native_target': targets.append(row)
            elif kind=='native':
                for event in row['rows']:
                    native[(event['layer'],event['message'])]+=1;pids[(event['pid'],event['layer'])]+=1
            elif kind=='raw':
                for event in row['rows']:
                    if event['flags']&1:raw['down']+=1
                    if event['flags']&2:raw['up']+=1
            elif kind=='web':
                for event in (row.get('sample') or {}).get('events',[]):web[event['kind']]+=1
            elif kind=='health':health.append(row)
    host=(identity or {}).get('pid')
    foreign_callbacks=sum(value for (pid,layer),value in pids.items() if pid!=host and layer in (3,4))
    footer=Path(str(path)+'.summary.json')
    return dict(identity=identity,native=[dict(layer=l,message=hex(m),count=n) for (l,m),n in sorted(native.items())],
                callbackProcesses=[dict(pid=p,layer=l,count=n) for (p,l),n in sorted(pids.items())],
                web=dict(web),raw=dict(raw),targets=targets,malformedLines=malformed,
                crossProcessWindowProcedureCoverage='observed_for_listed_messages' if foreign_callbacks else 'not_observed_or_unsupported',
                releaseDeliveryVerdict='requires_per_input_review_not_counter_subtraction',
                finalHealth=health[-1] if health else None,stop=json.loads(footer.read_text(encoding='utf-8')) if footer.exists() else None)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('report',type=Path);p.add_argument('--output',type=Path);a=p.parse_args()
    text=json.dumps(summarize(a.report),ensure_ascii=False,indent=2)
    if a.output:a.output.write_text(text,encoding='utf-8')
    else:print(text)
