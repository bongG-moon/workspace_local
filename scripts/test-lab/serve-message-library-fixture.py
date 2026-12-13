"""Local HTTP fixture for the production AX UI and message library. No external AI."""
import argparse
import gc
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[2]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--source', type=Path, default=ROOT, help='Optional baseline containing local_app/')
parser.add_argument('--references', action='store_true')
args = parser.parse_args()
sys.path.insert(0, str(args.source.resolve()))
(ROOT / 'build').mkdir(exist_ok=True)

def populate(app, target):
    now = int(time.time())
    ids = {}
    for key, title, rows in (
        ('tasks', '설비 운영 계획', [
            ('생산 일정 조정안을 검토해 줘.', '**설비 점검 일정부터 확정하는 게 좋겠습니다.**\n\n2라인은 수요일 오전에, 4라인은 금요일 오후로 나누면 두 라인이 동시에 멈추는 시간을 피할 수 있어요.\n\n1. 생산팀은 대체 생산 가능 물량을 확인합니다.\n2. 설비팀은 점검에 필요한 시간을 공유합니다.'),
            ('설비 점검 순서를 표로 정리해 줘.', '| 구분 | 담당 | 예정일 |\n| --- | --- | --- |\n| 2라인 | 설비팀 | 수요일 오전 |\n| 4라인 | 생산팀 | 금요일 오후 |'),
            ('회의에 필요한 자료도 알려 줘.', '생산 계획과 예비 부품 재고 현황을 준비해 주세요.')]),
        ('notes', '주간 회의 정리', [
            ('지난 회의에서 정한 내용만 다시 알려 줘.', '금요일까지 설비 점검 대상과 일정을 확인하고, 다음 회의에서 부품 발주 여부를 결정합니다.')]),
        ('report', '월간 품질 보고서', [
            ('월간 품질 보고서를 분석해 줘.', '검사 결과를 생산 라인별로 나누어 분석하고 있습니다.'),
            ('결과를 기다리는 동안 다음 분기에 확인할 지표를 정리해 줘.', '## 다음 분기 품질 점검 계획\n\n' +
             '\n\n'.join('### ' + heading + '\n\n' + body for heading, body in [
              ('1. 공정 불량률', '불량이 집중된 공정부터 확인합니다. 생산 물량이 변동하는 주에는 생산량과 불량 건수를 함께 비교해 주세요.'),
              ('2. 재작업 시간', '원인을 설비, 작업 조건, 자재로 나눈 뒤 재작업 시간이 긴 항목부터 살펴봅니다.'),
              ('3. 변경 이후의 효과', '변경 전후 4주간의 데이터를 같은 기준으로 모으고 일시적인 개선인지 확인합니다.'),
              ('4. 작업 조건', '정상 범위를 벗어난 시간과 생산 이력을 대조합니다. 주요 변경 시점에는 담당자와 조치 결과를 남깁니다.'),
              ('5. 고객 반품률', '출하 수량과 반품 수량을 같은 기간으로 맞추고 사유별로 분류해 주세요.'),
              ('6. 현장 피드백', '반복되는 작업 중단 사유와 개선 요청을 주간 회의에서 확인합니다.'),
              ('7. 후속 조치', '우선순위가 높은 조치부터 담당자와 기한을 정합니다. 완료 후 다음 주 지표를 다시 확인합니다.')]))]),
        ('large', '검사 기록 모음', [('검사 기록 ' + str(i), '검사 수치 확인 ' + str(i) + ' / ' + '작업 조건 확인 완료. ' * 30) for i in range(74)]),
        ('chat', '상반기 일정 메모', [('일반 대화의 설비 점검 메모', '일반 대화용으로 따로 정리했습니다.')])):
        folder = target / key
        folder.mkdir()
        created = app.create(title=title, kind='chat') if key == 'chat' else app.create(str(folder), True, title=title)
        sid = ids[key] = created['id']
        item = app.get(sid)
        for i, pair in enumerate(rows):
            run = f'run-{key}-{i}'
            for role, text in zip(('user', 'assistant'), pair):
                item['messages'].append({'role':role, 'runId':run, 'text':text, 'createdAt':now-600+i*2+(role=='assistant')})
        item.update(state='done', lastRunId=run, updated=now-len(ids)*60, lastActivityAt=now-len(ids)*60)
        if key == 'report':
            item['backgroundTaskState'] = {'revision':1, 'connectionGeneration':'test', 'tasks':[{
                'taskId':'analysis', 'runId':'run-report-0', 'type':'local_bash', 'state':'completed',
                'startedAt':now-550, 'updatedAt':now-90, 'finishedAt':now-90, 'description':'보고서 분석',
                'completionReceipt':{'id':'a'*64,'seen':False}}]}
        app.save(sid)
    return ids

def populate_references(app, target):
    from local_app.message_library import entry_id
    now = time.time()
    ids = {}
    marks = []
    for i,(key,title,ask,answer) in enumerate([
        ('report','12월 출고 정산 보고서','12월 출고 1,250개, 반품 확정 30개, 정산 1,210개야. 보고서에 넣을 수 있게 정리해 줘.',
         '### 12월 출고 및 정산 현황\n\n| 구분 | 수량 | 비고 |\n| --- | ---: | --- |\n| 총 출고 | 1,250개 | 12월 출고 내역 |\n| 반품 확정 | 30개 | 반품 승인 완료 |\n| 정산 완료 | 1,210개 | 정산 내역 기준 |\n\n출고 수량과 정산 수량은 **40개** 차이가 납니다. 반품 확정분을 정산에서 어떻게 처리하는지에 따라 최종 차이가 달라집니다.'),
        ('settle','예시 정산 차이 검증','집계 단위는 7개 묶음이야. 반품은 어떻게 처리해?',
         '총 출고 수량에서 반품 확정분을 먼저 제외하세요. 남은 수량에서 정산 완료분을 빼면 미정산 수량을 구할 수 있어요. 검산 코드는 AXR-5716입니다.'),
        ('returns','반품 내역 대조','어떤 건을 반품에서 제외해?', '반품 접수만 된 건은 제외하고, 마감일까지 승인이 끝난 건만 반영합니다.'),
        ('month','월간 실적 보고서','보고 문장 작성 원칙을 정리해 줘.', '보고서 첫 문장에는 차이 수량과 원인을 적고, 확인이 필요한 항목은 별도로 구분합니다.'),
        ('quarter','분기별 납기 현황','자료를 요약해 줘.', '예정 납기와 실제 도착일을 비교합니다.')]):
        folder=target/title
        folder.mkdir()
        sid=ids[key]=app.create(str(folder),True,title=title)['id']
        item=app.get(sid)
        if key=='settle':
            item['messages'].extend([
                {'role':'user','runId':'prior','text':'이번 검증의 기준 창고는 어디야?','createdAt':now-i*86400-124},
                {'role':'assistant','runId':'prior','text':'기준 창고는 KX-83입니다.','createdAt':now-i*86400-123},
            ])
        for role,text in [('user',ask),('assistant',answer)]:
            item['messages'].append({'role':role,'runId':'run-'+key,'text':text,'createdAt':now-i*86400-120+(role=='assistant')})
        if key=='settle':
            for name,text in [('마감 기준표.csv','구분,추가 보류 수량,승인 코드\n국내,3,VP-3928'),('검토 메모.txt','EXCLUDED-7239')]:
                path=folder/name
                path.write_text(text,encoding='utf-8')
                item['messages'][-2].setdefault('files',[]).append(str(path))
        item.update(state='done',lastRunId='run-'+key,updated=now-i*86400,lastActivityAt=now-i*86400)
        app.save(sid)
        row = item['messages'][-1]
        marks.append(dict(id=sid, entryId=entry_id(sid, len(item['messages'])-1, row), bookmarked=True))
    for mark in reversed(marks):
        app.message_library.change(app, mark)
    return ids

def private_bytes():
    try:
        import psutil
    except ImportError:
        return None
    info = psutil.Process().memory_info()
    return getattr(info, 'private', None)

def main():
    with tempfile.TemporaryDirectory(dir=ROOT / 'build', prefix='msg-') as folder:
        base = Path(folder)
        os.environ.update(LOCALAPPDATA=str(base / 'local'), CLAUDE_CONFIG_DIR=str(base / 'claude'))
        (base / 'claude').mkdir()
        from local_app.server import LocalApp, Server
        state = base / 'state'
        app = LocalApp(state, demo=True)
        ids = populate_references(app, base) if args.references else populate(app, base)
        app.close()
        # A cold load exercises reading saved messages with the real store.
        while True:
            app = LocalApp(state, demo=True)
            server = Server(app)
            thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval':.1}, daemon=True)
            thread.start()
            print(json.dumps({'url':server.origin + '/#token=' + app.token, 'ids':ids}), flush=True)
            try:
                for line in sys.stdin:
                    if line.strip() == 'memory':
                        gc.collect()
                        print(json.dumps({'privateBytes':private_bytes(), 'activeBodies':sum(
                            not row.get('_historyUnloaded') for row in app.sessions.values())}), flush=True)
                    elif line.strip() == 'restart':
                        break
                    else:
                        return
                else:
                    return
            finally:
                server.shutdown()
                server.server_close()
                thread.join(3)
                app.close()

if __name__ == '__main__':
    main()
