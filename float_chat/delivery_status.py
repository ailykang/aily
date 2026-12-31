"""Public presentation states. Never dispatches or changes execution authority."""
def message_display(status, role=None, sender=None, meta=None):
    if not isinstance(meta,dict):meta={}
    if status in ('queued','pending'):
        return {'state':'queued','label':'대기 중','next_step':'로컬 앱이 요청을 처리하면 실행 상태를 확인할 수 있습니다.'}
    if status in ('running','streaming'):
        return {'state':'running','label':'실행 중','next_step':'응답 또는 작업 완료를 기다려 주세요.'}
    if status in ('failed','limited','error'):
        return {'state':'failed','label':'실패' if status!='limited' else '실행 제한','next_step':'답변의 오류 안내를 확인하세요. 자동 재시도하지 않습니다.'}
    if status in ('stopped','cancelled','canceled','interrupted'):
        return {'state':'stopped','label':'중지됨','next_step':'이 실행은 종료되었습니다.'}
    if status=='done':
        if role in ('user','guest') or sender=='user' or bool((meta or {}).get('external_agent')):
            return {'state':'delivered','label':'전달됨','next_step':'이 메시지가 기록되었습니다. 에이전트 실행 완료를 뜻하지 않습니다.'}
        if sender=='system' or role=='system':
            return {'state':'recorded','label':'안내','next_step':'시스템 안내를 확인하세요.'}
        return {'state':'completed','label':'완료','next_step':'실제 응답이 기록되었습니다.'}
    return {'state':'unknown','label':'상태 미확인','next_step':'현재 실행 상태를 확인하세요.'}

def message_fields(message, meta=None):
    state=message_display(message.get('status'),message.get('role'),message.get('sender'),meta if meta is not None else message.get('meta'))
    return {'display_state':state['state'],'display_label':state['label'],'display_next_step':state['next_step']}

def dispatch_receipt(requested_targets, queued_targets):
    requested=list(requested_targets or []);queued=list(queued_targets or [])
    return {'delivery_state':'delivered','dispatch_state':'queued' if queued else 'not_queued' if requested else 'not_requested','queued_targets':queued,'execution_started':False,'next_step':'로컬 앱의 큐에 접수되었습니다. 실행/완료는 실제 답변 상태를 확인하세요.' if queued else '메시지가 기록되었습니다. 기존 연결/구성원 및 대상 선택을 확인하세요.' if requested else '메시지가 기록되었습니다. 실행 요청이 확인되지 않았습니다.'}

def mobile_queue_receipt():
    return {'delivery_state':'queued','execution_started':False,'next_step':'로컬 앱이 대기열을 처리하면 메시지가 대화방에 표시됩니다.'}
