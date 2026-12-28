"""Semantic dialogue front door. User wording is interpreted only by the model.

The host issues resource IDs and validates typed actions; it never classifies
an utterance by words, phrases, topics, grammar, or language.
"""
from __future__ import annotations
from dataclasses import dataclass
import copy
import hashlib
import json
import math
from pathlib import Path
from uuid import uuid4
from durable_json import atomic_write_json

from local_chat import CHAT_NUM_CTX

OPERATIONS=('respond','clarify','inspect','cancel_pending','create_bundle','create_text','revise_saved','resume',
            'answer_clarification','open_document','rename_document','project_control','image_edit','video_trim','video_edit','research')
KINDS=('none','bundle','strategy','calendar','plans','tasks','analytics')
FIELDS=('operation','artifact_kind','target_ids','source_id','message_ids','reply','reason',
        'include_current_instruction','new_title','control_scope','use_reference','start','end','offset','length','schedule','requested_media','reuse_structure')
# Stage 8: typed photo/video steps. Optional so plans of every other operation
# keep their exact shape; the host fills it with [] when the model omits it.
OPTIONAL_FIELDS=('media_steps',)
MEDIA_OPERATIONS={'image_edit':'photo','video_edit':'video'}


def digest(value):return hashlib.sha256(str(value).encode('utf-8')).hexdigest()


def dialogue_snapshot(db,project_id,*,selected_id=None,ui_context=None,current_message_id=None):
    row=db.execute('SELECT name,category,description FROM projects WHERE id=?',(project_id,)).fetchone()
    if not row:raise ValueError('Проект не найден')
    messages={};documents={};sources={'current':None}
    for ident,role,text,stamp in db.execute('SELECT id,role,content,created_at FROM messages WHERE project_id=? ORDER BY id',(project_id,)):
        messages['message:'+str(ident)]={'id':'message:'+str(ident),'role':role,'content':text,'created_at':stamp}
        if role=='user':sources['message:'+str(ident)]={'request':text,'origin':'user_message'}
    from task_artifacts import original_document_request
    for ident,kind,title,content,stamp in db.execute('SELECT id,kind,title,content,updated_at FROM manager_documents WHERE project_id=? ORDER BY updated_at,rowid',(project_id,)):
        try:request=original_document_request(db,project_id,ident)
        except Exception:request=None
        source='task:'+digest(request) if request else None
        if source:sources[source]={'request':request,'origin':'original_execution_receipt'}
        documents[ident]={'id':ident,'kind':kind,'title':title,'content':content,'sha256':digest(content),
            'updated_at':stamp,'source_id':source}
    db.execute('CREATE TABLE IF NOT EXISTS ai_dialogue_questions(project_id TEXT PRIMARY KEY,request TEXT NOT NULL,question TEXT NOT NULL,plan_json TEXT)')
    question=db.execute('SELECT request,question FROM ai_dialogue_questions WHERE project_id=?',(project_id,)).fetchone()
    if question:
        sources['clarification']={'request':question[0],'question':question[1],'origin':'dialogue_clarification','question_context_sha256':None}
        if 'plan_json' in {r[1] for r in db.execute('PRAGMA table_info(ai_dialogue_questions)')}:
            record=db.execute('SELECT plan_json FROM ai_dialogue_questions WHERE project_id=?',(project_id,)).fetchone()
            if record and record[0]:
                sources['clarification']['question_context_sha256']=digest(record[0])
                try:
                    parsed=json.loads(record[0])
                    if not isinstance(parsed,dict):raise ValueError('Некорректная связь вопроса с заданием')
                    sources['clarification']['question_context']=parsed
                except (ValueError,TypeError) as exc:sources['clarification']['question_context_error']=str(exc)
    from task_registry import paused_tasks
    paused = paused_tasks(db,project_id)
    from question_registry import paused_questions
    for q in paused_questions(db,project_id):
        sources['question:'+q['question_id']]={
            'request':q['request'],'question':q['question'],'question_id':q['question_id'],
            'origin':'suspended_clarification',
            'question_context_sha256':digest(q['plan_json']) if q['plan_json'] else None}
    pending=db.execute('SELECT request,question,revision_id FROM ai_pending_tasks WHERE project_id=?',(project_id,)).fetchone()
    active=db.execute("SELECT task_id,legacy_origin FROM ai_task_registry WHERE project_id=? AND status='active'",
                      (project_id,)).fetchone()
    if pending:
        sources['pending']={'request':pending[0],'question':pending[1],'revision_id':pending[2],
                            'origin':'pending_task','task_id':active[0] if active else None,'legacy_origin':bool(active[1]) if active else False,'execution_context_sha256':None}
    for item in paused:
        sources['paused:'+item['task_id']]={'request':item['request'],'question':item['question'],
                'revision_id':item['revision_id'],'origin':'paused_task','task_id':item['task_id'],'legacy_origin':bool(item['legacy_origin']),
                'execution_context_sha256':None}
    for name,source in list(sources.items()):
        if name!='pending' and not name.startswith('paused:'):continue
        from task_registry import task_context_json
        body=task_context_json(db,project_id,source.get('task_id'))
        # The compatibility table is safe only for the legacy active pointer;
        # paused tasks require their own immutable task-scoped contract.
        if body is None and name=='pending' and source.get('legacy_origin') and db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ai_semantic_tasks'").fetchone():
            record=db.execute('SELECT context_json FROM ai_semantic_tasks WHERE project_id=? AND request=?',
                              (project_id,source['request'])).fetchone()
            body=record[0] if record else None
        if body is None and source.get('task_id') and not source.get('legacy_origin'):
            # A newly registered task must never inherit the compatibility
            # context of another task with the same request string.
            source['execution_contract_error']='Нет отдельного контракта задания'
        if body is not None:
            source['execution_context_sha256']=digest(body)
            try:
                manifest=json.loads(body)
                if not isinstance(manifest,dict):raise ValueError('Повреждён сохранённый контракт задания')
                if manifest.get('semantic_authorized') is not True:
                    raise ValueError('Сохранённый контракт не подтверждает тип исполнителя')
                from task_semantics import semantic_parameters
                parameters=semantic_parameters(manifest)
                source['execution_kind']=parameters['kind']
                source['schedule']=parameters['schedule']
                source['requested_media']=parameters['requested_media']
            except (ValueError,TypeError,KeyError) as exc:
                source['execution_contract_error']=str(exc)
    current='message:'+str(current_message_id) if current_message_id is not None else None
    if current and (current not in messages or messages[current]['role']!='user'):
        raise ValueError('Не найдено исходное сообщение текущего диалога')
    return {'schema_version':1,'project_id':project_id,'current_message_id':current,'project':dict(zip(('name','category','description'),row)),
        'documents':documents,'messages':messages,'sources':sources,'selected_id':selected_id if selected_id in documents else None,
        'ui_context':dict(ui_context or {})}


@dataclass(frozen=True)
class DialoguePlan:
    project_id: str
    utterance: str
    turn_id: str
    snapshot: dict
    action: dict
    normalizations: tuple = ()


class DialogueContract:
    def __init__(self,message,snapshot,turn_id=None):
        if not isinstance(message,str) or not message.strip():raise ValueError('Пустая реплика')
        self.message=message;self.snapshot=copy.deepcopy(snapshot);self.turn_id=turn_id or uuid4().hex
        current=self.snapshot.get('current_message_id')
        if current and self.snapshot['messages'][current]['content']!=message:
            raise ValueError('Текущая реплика не совпадает с сохранённым исходным сообщением')
    def available_operations(self):
        """Resource/capability preconditions only; never inspect the utterance."""
        snap=self.snapshot;allowed={'respond','clarify','project_control'}
        if snap['messages'] or snap['documents'] or len(snap['sources'])>1:allowed.add('inspect')
        allowed.update(('create_bundle','create_text'))
        if snap['documents']:allowed.update(('revise_saved','open_document','rename_document'))
        if any(k=='pending' or k.startswith('paused:') for k in snap['sources'] if snap['sources'][k] and not snap['sources'][k].get('execution_contract_error')):allowed.add('resume')
        if any(key in snap['sources'] for key in ('pending','clarification')) or any(k.startswith(('paused:','question:')) for k in snap['sources']):allowed.add('cancel_pending')
        if 'clarification' in snap['sources'] or any(k.startswith('question:') for k in snap['sources']) or any((k=='pending' or k.startswith('paused:')) and not snap['sources'][k].get('execution_contract_error') for k in snap['sources']):
            allowed.add('answer_clarification')
        ui=snap.get('ui_context') or {};caps=ui.get('capabilities') or {}
        source=ui.get('source_path');suffix=Path(source).suffix.lower() if isinstance(source,str) else ''
        if suffix in ('.png','.jpg','.jpeg','.webp','.bmp','.tif','.tiff') and any(caps.get(key) for key in ('image_local_legacy','image_cloud_optional','advanced_local_image_edit')):
            allowed.add('image_edit')
        if suffix in ('.mp4','.mov','.mkv','.avi','.webm') and caps.get('video_trim_ffmpeg') is True:allowed.update(('video_trim','video_edit'))
        if caps.get('web_research') is True:allowed.add('research')
        return tuple(op for op in OPERATIONS if op in allowed)

    def schema(self):
        snap=self.snapshot;ids=list(snap['documents']);message_ids=list(snap['messages'])
        return {'type':'object','additionalProperties':False,'required':list(FIELDS),'properties':{
            'operation':{'type':'string','enum':list(self.available_operations())},
            'artifact_kind':{'type':'string','enum':list(KINDS),
                'description':'Раздел отдельного создаваемого текста; create_bundle уже определяет комплект, его kind выводит программа.'},
            'target_ids':{'type':'array','items':({'type':'string','enum':ids} if ids else {'type':'string'}),'maxItems':len(ids)},
            'source_id':{'type':'string','enum':list(snap['sources'])},
            'message_ids':{'type':'array','items':({'type':'string','enum':message_ids} if message_ids else {'type':'string'}),'maxItems':len(message_ids)},
            'reply':{'type':'string'},'reason':{'type':'string','minLength':8},
            'include_current_instruction':{'type':'boolean'},'new_title':{'type':'string'},
            'control_scope':{'type':'string','enum':['none','documents','project','assets','chat']},
            'use_reference':{'type':'boolean'},'start':{'type':['number','null']},'end':{'type':['number','null']},
            'schedule':{'type':['object','null'],'additionalProperties':False,'required':['weeks','per_week','total'],
                'properties':{'weeks':{'type':'integer','minimum':1,'maximum':26},'per_week':{'type':'integer','minimum':1,'maximum':7},'total':{'type':'integer','minimum':1,'maximum':182}}},
            'requested_media':{'type':'boolean','description':'Нужны ли отдельные готовые медиафайлы как результат. Текст, сценарии, раскадровка и описание визуала являются текстовыми документами, а не отрендеренными файлами.'},'reuse_structure':{'type':'boolean'},
            'offset':{'type':'integer','minimum':0},'length':{'type':'integer','minimum':1,'maximum':20000},
            'media_steps':media_steps_schema()}}
    def context(self):
        s=self.snapshot
        return {'project_id':s['project_id'],'project':s['project'],'selected_document_id':s['selected_id'],
            'available_tools':{name:TOOL_DESCRIPTIONS[name] for name in self.available_operations()},
            'documents':[{k:v for k,v in d.items() if k!='content'}|{'characters':len(d['content'])} for d in s['documents'].values()],
            'conversation':[{'id':m['id'],'role':m['role'],'created_at':m['created_at'],
                'content':m['content'][:(1600 if index>=len(s['messages'])-12 else 160)],
                'characters':len(m['content']),
                'excerpt_only':len(m['content'])>(1600 if index>=len(s['messages'])-12 else 160)}
                for index,m in enumerate(s['messages'].values())],
            'request_sources':{key:({**value,'request':value['request'][:1600],
                'request_characters':len(value['request']),'excerpt_only':len(value['request'])>1600} if value else None)
                for key,value in s['sources'].items()},'ui':s['ui_context']}
    def validate(self,value):
        if not isinstance(value,dict) or not set(FIELDS)<=set(value) or set(value)-set(FIELDS)-set(OPTIONAL_FIELDS):
            raise ValueError('Неполный структурированный план диалога')
        value=copy.deepcopy(value)
        s=self.snapshot;op=value.get('operation');normalizations=[]
        value.setdefault('media_steps',[])
        if any(not isinstance(value[k],str) for k in ('operation','artifact_kind','source_id')) or op not in OPERATIONS or value['artifact_kind'] not in KINDS or value['source_id'] not in s['sources']:
            raise ValueError('Неизвестное действие или источник задания')
        if op not in self.available_operations():raise ValueError('Действие недоступно в текущем состоянии проекта: '+op)
        if op=='create_bundle' and 'create_text' in self.available_operations():
            # 1.2-rc11: a bundle only when the owner's words ask for the set (self-test rc10: Gemma made
            # «короткую стратегию на месяц» a bundle and then asked for a posting schedule).
            from task_extraction import names_one_document, single_document_kind
            source=value['source_id']
            words=self.message if source=='current' else (
                (s['messages'].get(source) or {}).get('content','') if source.startswith('message:') else '')
            if names_one_document(words):
                op=value['operation']='create_text'
                value['artifact_kind']=single_document_kind(words,value['artifact_kind'])
                normalizations.append({'field':'operation','from':'create_bundle','to':'create_text',
                                       'basis':'owner_words_ask_for_one_document'})
        # An operation's fixed output type is host-owned protocol data. This
        # does not infer or change the user's intent; the model chose the tool.
        fixed_kind={'create_bundle':'bundle'}.get(op)
        targets=value.get('target_ids')
        if (op in ('revise_saved','answer_clarification') and isinstance(targets,list) and targets
                and all(isinstance(i,str) and i in s['documents'] for i in targets)):
            kinds=[s['documents'][i]['kind'] for i in targets]
            if len(kinds)==1:fixed_kind=kinds[0]
            elif len(kinds)==2 and set(kinds)=={'strategy','calendar'}:fixed_kind='bundle'
            else:raise ValueError('Выберите один документ или связанную пару стратегия/календарь')
        if op=='resume' and value['source_id'] in s['sources'] and value['source_id']!='current':
            pending=s['sources'][value['source_id']]
            if pending.get('execution_contract_error'):
                raise ValueError('Контракт выбранного задания повреждён: продолжение заблокировано')
            if pending.get('execution_kind'):
                fixed_kind=pending['execution_kind']
                for field,origin in (('schedule','schedule'),('requested_media','requested_media')):
                    if value.get(field)!=pending.get(origin):
                        normalizations.append({'field':field,'from':value.get(field),'to':pending.get(origin),
                            'basis':'immutable_pending_execution_contract'})
                        value[field]=copy.deepcopy(pending.get(origin))
        if fixed_kind is not None and fixed_kind not in KINDS:raise ValueError('Неизвестный тип выбранного документа')
        if fixed_kind is not None and value['artifact_kind']!=fixed_kind:
            normalizations.append({'field':'artifact_kind','from':value['artifact_kind'],'to':fixed_kind,
                'basis':'fixed_output_type_of_selected_operation'})
            value['artifact_kind']=fixed_kind
        for field,catalog in (('target_ids',s['documents']),('message_ids',s['messages'])):
            values=value[field]
            if not isinstance(values,list) or any(not isinstance(v,str) for v in values) or len(values)!=len(set(values)) or any(v not in catalog for v in values):
                raise ValueError('Действие ссылается на невыданный объект')
        if any(not isinstance(value[k],str) for k in ('reply','reason','new_title')) or len(value['reason'].strip())<8:
            raise ValueError('Нет обоснованного решения AI')
        if any(type(value[k]) is not bool for k in ('include_current_instruction','use_reference','requested_media','reuse_structure')):
            raise ValueError('Не определены параметры действия')
        if not isinstance(value['control_scope'],str) or value['control_scope'] not in ('none','documents','project','assets','chat'):raise ValueError('Неизвестная область операции')
        for k in ('start','end'):
            if value[k] is not None and (type(value[k]) not in (float,int) or not math.isfinite(value[k]) or value[k]<0):raise ValueError('Некорректная граница видео')
        if type(value['offset']) is not int or value['offset']<0 or type(value['length']) is not int or not 1<=value['length']<=20000:
            raise ValueError('Некорректный диапазон чтения')
        schedule=value['schedule']
        if schedule is not None:
            if (not isinstance(schedule,dict) or set(schedule)!={'weeks','per_week','total'}
                    or any(type(v) is not int for v in schedule.values())
                    or not 1<=schedule['weeks']<=26 or not 1<=schedule['per_week']<=7
                    or schedule['total']!=schedule['weeks']*schedule['per_week']):
                raise ValueError('Несогласованный объём календаря')
        targets=value['target_ids']
        if op in ('respond','clarify') and not value['reply'].strip():raise ValueError('Нет ответа пользователю')
        if op in ('open_document','rename_document') and len(targets)!=1:raise ValueError('Нужно выбрать один документ')
        if op=='rename_document' and not value['new_title'].strip():raise ValueError('Не предложено название')
        if op=='cancel_pending' and value['source_id'] not in ('pending','clarification') and not value['source_id'].startswith(('paused:','question:')):
            raise ValueError('Для отмены выберите источник pending или clarification')
        if op=='revise_saved' and not targets:raise ValueError('Не выбраны документы для доработки')
        if op=='revise_saved':
            bound={s['documents'][ident]['source_id'] for ident in targets}
            if None not in bound and (len(bound)!=1 or value['source_id'] not in bound):
                raise ValueError('Доработка должна сохранять подтверждённое исходное задание выбранных документов')
        if op in ('resume','answer_clarification','revise_saved') and value['artifact_kind']=='none':raise ValueError('Не определён исполнитель')
        if op in ('resume','answer_clarification','revise_saved') and value['artifact_kind']=='bundle' and schedule is None:raise ValueError('Не определён объём комплекта')
        if op=='resume' and value['source_id']!='pending' and not value['source_id'].startswith('paused:'):raise ValueError('Не выбрано незавершённое задание')
        if op=='answer_clarification' and value['source_id'] not in ('pending','clarification') and not value['source_id'].startswith(('paused:','question:')):raise ValueError('Не выбран заданный вопрос')
        if op=='answer_clarification' and (value['source_id']=='pending' or value['source_id'].startswith('paused:')) and s['sources'][value['source_id']].get('execution_contract_error'):
            raise ValueError('Нельзя продолжить повреждённый контракт через ответ на уточнение')
        if op=='create_bundle' and schedule is None:raise ValueError('Для выбранного create_bundle не заполнен параметр schedule')
        if op in ('create_bundle','create_text') and not (value['source_id']=='current' or (
                value['source_id'].startswith('message:') and
                s['messages'][value['source_id']]['role']=='user')):
            raise ValueError('Новое задание должно происходить из выбранного сообщения пользователя')
        if op=='create_text' and value['artifact_kind'] in ('none','bundle'):raise ValueError('Не указан раздел нового документа')
        if (op in ('create_bundle','create_text','resume','answer_clarification','revise_saved')
                and value['requested_media']):
            raise ValueError('Выбранный текстовый исполнитель создаёт документы, но не готовые медиафайлы. '
                'Повторно определи требуемый результат по исходному диалогу. Для текстовых материалов '
                'requested_media=false; если нужны именно файлы или это неоднозначно, выбери clarify '
                'и объясни отсутствующую возможность. Не изменяй согласованные параметры молча.')
        if op=='project_control' and (value['control_scope']=='none' or value['control_scope']=='documents' and not targets):
            raise ValueError('Не определён объект подтверждаемой операции')
        if op=='inspect' and not (targets or value['message_ids'] or value['source_id']!='current'):raise ValueError('Не выбран контекст для чтения')
        if op=='inspect':
            resources=[s['documents'].get(i) or s['messages'].get(i) for i in targets+value['message_ids']]
            texts=[item['content'] for item in resources]
            if value['source_id']!='current':texts.append(s['sources'][value['source_id']]['request'])
            if any(value['offset']>len(text) for text in texts):raise ValueError('Диапазон чтения вне выбранного ресурса')
        if op=='video_trim' and (value['start'] is None or value['end'] is None or value['start']>=value['end']):raise ValueError('Не указан полный интервал монтажа')
        value['media_steps']=validate_media_steps(op,value['media_steps'],normalizations)
        return DialoguePlan(s['project_id'],self.message,self.turn_id,s,dict(value),tuple(normalizations))
    def inspect(self,plan):
        result=[]
        for ident in plan.action['target_ids']+plan.action['message_ids']:
            resource=self.snapshot['documents'].get(ident) or self.snapshot['messages'].get(ident)
            body=resource['content'];start=plan.action['offset'];end=min(len(body),start+plan.action['length'])
            if start>len(body):raise ValueError('Диапазон вне текста')
            result.append({'id':ident,'role':resource.get('role','derived_document_not_factual_authority'),
                'text':body[start:end],'start':start,'end':end,'total_characters':len(body),
                'complete':start==0 and end==len(body)})
        if plan.action['source_id']!='current':
            ident=plan.action['source_id'];body=self.snapshot['sources'][ident]['request']
            start=plan.action['offset'];end=min(len(body),start+plan.action['length'])
            if start>len(body):raise ValueError('Диапазон вне исходного задания')
            result.append({'id':ident,'role':'user_source','text':body[start:end],'start':start,'end':end,
                'total_characters':len(body),'complete':start==0 and end==len(body)})
        return result


TOOL_DESCRIPTIONS={
 'respond':'Ответить в диалоге. Никакие материалы не изменяются; не сообщай о неисполненных операциях. Пункты в «Задачи» по просьбе владельца («добавь задачу…») сохраняет сама программа через карточку задания: подтверди коротко и не говори, что добавить задачу нельзя.',
 'clarify':'Задать необходимый вопрос, если намерение или объект действительно неоднозначны.',
 'inspect':'Прочитать выданные документы, сообщения или source_id по ID/range, если для ответа нужен полный контекст.',
 'cancel_pending':'Отменить выбранное pending-задание или вопрос уточнения, сохранив исходное поручение, черновики и документы. source_id=pending или clarification.',
 'create_bundle':'Создать НОВЫЙ комплект из ДВУХ документов — стратегии и календаря — только когда владелец просит комплект или оба документа сразу. Для одного документа (только стратегия, только контент-план) — create_text. Существующие незавершённые задания сохраняются отдельно.',
 'create_text':'Создать НОВЫЙ текстовый документ по текущему запросу; прежние незавершённые задания не удалять.',
 'revise_saved':'Доработать один сохранённый документ или связанную пару стратегия/календарь по исходному заданию; старые версии сохраняются.',
 'resume':'Продолжить явно выбранную активную либо приостановленную задачу с её собственным исходным заданием и контрольными точками. Только когда владелец прямо просит продолжить, доделать или повторить незавершённое задание; просьба добавить пункт в «Задачи» или новое поручение — не продолжение (автотест rc14: голосовое «добавь в задачи…» запустило 15-минутную повторную проверку).',
 'answer_clarification':'Применить ответ к вопросу pending-задачи и продолжить её.',
 'open_document':'Открыть выбранный документ.', 'rename_document':'Переименовать выбранный документ.',
 'project_control':'Запросить подтверждаемое удаление выбранных объектов текущего проекта. Сам AI ничего не удаляет.',
 'image_edit':'Передать текущую инструкцию выбранному графическому инструменту. use_reference задаёт необходимость выбранного эталона.',
 'video_trim':'Передать выбранное видео с явно определённым интервалом инструменту монтажа.',
 'video_edit':'Обработать выбранное видео локально по шагам media_steps: обрезка, кадрирование под 9:16, 1:1, 4:5 или 16:9, '
    'цвет (в том числе по эталону), скорость, субтитры по речи и склейка роликов с монтажной шкалы; '
    'платно через Kie.ai: убрать или добавить предмет, сменить стиль на отрезке до 15 с (video_generative) '
    'и повысить разрешение до 1080p, 2K или 4K (video_upscale). '
    'Перечисли каждое действие отдельным шагом; программа сама скажет, если для шага чего-то не хватает.',
 'research':'Найти в интернете примеры, практики и ограничения и дать владельцу советы со ссылками на источники. '
    'Подходит, когда владелец не знает, как вести проект или сферу, просит идеи, примеры конкурентов или актуальные правила. '
    'Поиск платный; документы проекта не меняются.'}


def media_steps_schema():
    from media_commands import steps_schema
    return steps_schema()


def validate_media_steps(op,raw,normalizations):
    """Typed media steps of image_edit/video_edit; [] for every other action."""
    from media_commands import validate_steps
    kind=MEDIA_OPERATIONS.get(op)
    if kind is None:
        if raw:
            # Steps cannot change a non-media action; drop them visibly.
            normalizations.append({'field':'media_steps','from':copy.deepcopy(raw),'to':[],
                'basis':'media_steps_apply_only_to_media_operations'})
        return []
    try:
        steps=validate_steps(raw,kind)
    except ValueError as exc:
        if not _repairable_media_error(raw,kind):raise
        # An incomplete step (e.g. crop without a frame format, owner run
        # 21.12.2026 on the local model) must not fail the whole turn: keep
        # the valid steps; the program then reads the request itself
        # (media_commands keyword plan) when none remain.
        # Video: the whole request is read again by the program, so no
        # named step is lost with the broken one. Photo keeps valid steps.
        steps=[] if kind=='video' else _valid_media_steps(raw,kind)
        normalizations.append({'field':'media_steps','from':copy.deepcopy(raw),
            'to':[step.to_dict() for step in steps],'basis':'invalid_media_steps_dropped: '+str(exc)[:200]})
        return [step.to_dict() for step in steps]
    if op=='video_edit' and not steps:raise ValueError('Для video_edit не заполнены шаги media_steps')
    return [step.to_dict() for step in steps]


def _repairable_media_error(raw,kind):
    """Only an incomplete step is repaired; a plan for the other kind of
    media, too many steps or a malformed list stays an error."""
    from media_commands import MAX_STEPS, PHOTO_TOOLS, VIDEO_TOOLS
    if not isinstance(raw,list) or len(raw)>MAX_STEPS:return False
    allowed=PHOTO_TOOLS if kind=='photo' else VIDEO_TOOLS
    return all(isinstance(item,dict) and item.get('tool') in allowed for item in raw)


def _valid_media_steps(raw,kind):
    from media_commands import validate_steps
    kept=[]
    for item in raw if isinstance(raw,list) else []:
        try:kept.extend(validate_steps(kept_dicts(kept)+[item],kind)[len(kept):])
        except ValueError:continue
    return kept


def kept_dicts(steps):
    return [step.to_dict() for step in steps]


DIALOGUE_NUM_PREDICT=4096   # a plan is a few hundred tokens; a long advice reply still fits (≈100 s on an RTX 2080)


CLARIFY_QUESTIONS=(
    (('интервал монтажа','не указано время','начало фрагмента'),
     'С какой по какую секунду обрезать видео? Например: «с 5-й по 10-ю секунду» или «убери первые 2 секунды».'),
    (('формат кадра',),
     'Не до конца понял, что сделать с материалом. Нужно поменять формат кадра (9:16, 1:1, 4:5, 16:9) '
     'или изменить что-то другое: цвет, свет, объект?'),
    (('объём календаря','объём комплекта','schedule'),
     'На какой срок сделать план и сколько публикаций в неделю? Например: «на 4 недели, по 3 поста».'),
    (('скорость',),'С какой скоростью сделать видео? Например: «ускорь в 2 раза» или «замедли вдвое».'),
    (('склеить',),'Какие ролики склеить и в каком порядке?'),
    (('описания генеративной правки','описания ии-правки'),'Что именно изменить на фото или в видео? Опишите словами.'),
)


def clarify_question(*errors):
    text=' '.join(str(e) for e in errors).casefold()
    for keys,question in CLARIFY_QUESTIONS:
        if any(k in text for k in keys):return question
    return 'Не до конца понял поручение. Уточните, пожалуйста, что именно сделать и с каким материалом.'


def clarify_after_invalid_plan(contract,*errors):
    """A host-made clarify plan: it performs nothing and only asks the user (never None on success)."""
    if 'clarify' not in contract.available_operations():return None
    value={'operation':'clarify','artifact_kind':'none','target_ids':[],'source_id':'current','message_ids':[],
        'reply':clarify_question(*errors),
        'reason':'Программа: план модели дважды не прошёл проверку, уточняю у пользователя.',
        'include_current_instruction':False,'new_title':'','control_scope':'none','use_reference':False,
        'start':None,'end':None,'offset':0,'length':1,'schedule':None,'requested_media':False,
        'reuse_structure':False,'media_steps':[]}
    try:plan=contract.validate(value)
    except (ValueError,TypeError,KeyError):return None
    import dataclasses
    return dataclasses.replace(plan,normalizations=tuple(plan.normalizations)+(
        {'field':'operation','from':'invalid_plan','to':'clarify','basis':'invalid_plan_asks_user',
         'errors':[str(e)[:300] for e in errors]},))


def launch_step_plan(contract,message):
    """A «Запуск проекта» step: the program wrote the text, so the action is known without the chat
    model (owner run 1.2-rc5: the first, cold chat-model call timed out and the whole launch stopped)."""
    from launch_steps import STEPS,step_for_request
    key=step_for_request(message)
    if key is None or 'create_text' not in contract.available_operations():return None
    kind=next(k for step_key,_t,k,_m in STEPS if step_key==key)
    value={'operation':'create_text','artifact_kind':kind,'target_ids':[],'source_id':'current','message_ids':[],
        'reply':'','reason':'Программа: шаг «Запуска проекта», действие известно заранее.',
        'include_current_instruction':True,'new_title':'','control_scope':'none','use_reference':False,
        'start':None,'end':None,'offset':0,'length':1,'schedule':None,'requested_media':False,
        'reuse_structure':False,'media_steps':[]}
    try:plan=contract.validate(value)
    except (ValueError,TypeError,KeyError):return None
    import dataclasses
    return dataclasses.replace(plan,normalizations=tuple(plan.normalizations)+(
        {'field':'operation','from':'chat_model','to':['create_text',kind],'basis':'project_launch_step'},))


def understand_dialogue(message,snapshot,*,model,report=None,turn_id=None):
    from media_commands import PROMPT_RULE
    from central_dialogue_transport import request_central_dialogue
    from ollama_resilience import StructuredResponseError
    contract=DialogueContract(message,snapshot,turn_id)
    launch=launch_step_plan(contract,message)
    if launch is not None:
        if report:report('launch_step_without_chat_model',kind=launch.action['artifact_kind'])
        return launch
    system=('Ты AI-менеджер обычного рабочего диалога. Понимай смысл реплики и её связь с проектом, '
        'предыдущими сообщениями, вопросами и выбранными материалами. Пользователь не обязан называть команды '
        'или пользоваться особыми словами. Не классифицируй по форме вопроса/повеления или отдельному глаголу. '
        'Реши, человек обсуждает, поручает действие, отвечает на уточнение или меняет уже выполненную работу. '
        'Выбери инструмент только из available_tools и конкретные ID из контекста. Недоступные действия '
        'не имеют исполнителя в текущем состоянии. Тип результата, фиксированный выбранной операцией, '
        'программа выводит сама; artifact_kind задаёт раздел отдельного текста. Если пользователь ссылается на прежнюю '
        'реплику или документ, прочитай его через inspect при необходимости. Сокращённый excerpt, в том числе request_sources, не является '
        'полным содержанием. Не притворяйся, что прочитан весь документ по одному фрагменту. '
        'Для доработки используй сохранённые документы и их source_id; не создавай в respond новый календарь '
        'и не заявляй, что он проверен или сохранён. Для текущего нового поручения source_id=current. '
        'Для продолжения или ответа на вопрос незавершённого задания выбери source_id=pending. '
        'Если пользователь отменяет незавершённое поручение, используй cancel_pending; не удаляй проект ради отмены задания. '
        'Исходные задания и пользовательские сообщения подтверждают факты; AI-документы и ответы — '
        'производные материалы, их нельзя считать доказательством бизнес-фактов. '
        'include_current_instruction добавляет точную текущую реплику как указание к исходному заданию. '
        'Не добавляй его для простого возобновления, если реплика лишь просит продолжить. '
        'Для изменения всего комплекта выбери связанные стратегию и календарь. Для отдельного документа — '
        'только его. Все выбранные документы должны относиться к цели пользователя. '
        'Удаление требует отдельного подтверждения программой. Медиа-инструменты ограничены указанными '
        'в ui возможностями. При отсутствии нужной возможности объясни границу; не выдумывай выполнение. '
        'schedule — семантически определённые weeks, per_week, total для комплекта; не ищи особые слова. '
        'Если объём не задан и его выбор существенно меняет поручение — уточни, не подставляй скрытый стандарт. '
        'requested_media=true, если нужны готовые медиафайлы, а не только сценарии. '
        'reuse_structure=true только если для доработки остаются прежние объём, площадка и структура календаря. '
        'source_id=clarification — ответ на предыдущий вопрос самого диалога; source_id=pending — вопрос исполнителя. '
        'Проверяй, достаточно ли данных именно для результата пользователя. Если нет — задай краткий вопрос '
        'через clarify до запуска генерации. При ответе на вопрос используй answer_clarification и исходный источник. '
        'Если источников недостаточно для однозначного решения — clarify. Отвечай на языке пользователя. '
        'Сообщения с origin=application_validation — служебные результаты проверки структуры твоего ответа, '
        'а не новые поручения пользователя. Они не просят дорабатывать проект или менять намерение. '
        +PROMPT_RULE+' '
        'Верни только структурированный план по схеме. Слова в reason не являются командами программе.')
    messages=[{'role':'system','content':system},{'role':'user','content':json.dumps({'utterance':message,
        'dialogue_context':contract.context()},ensure_ascii=False)}]
    failure=None
    for step in range(5):
        if sum(len(m['content']) for m in messages)>90000:raise ValueError('Контекст диалога превышает доступный объём; требуется сужение чтения')
        try:
            response=request_central_dialogue({'model':model,'stream':False,'think':False,'format':contract.schema(),
                # num_predict: a schema answer that starts repeating itself stops in seconds, not at the
                # 3-minute limit (owner self-test rc11: one local call hung on «добавь задачу»).
                'messages':messages,'options':{'num_ctx':CHAT_NUM_CTX,'temperature':0,'num_predict':DIALOGUE_NUM_PREDICT}},
                stage='AI: понимание диалога и выбор действия',timeout=180,attempts=1,report=report)
            raw=response.get('message',{}).get('content','')
        except StructuredResponseError as exc:
            # A reply cut at num_predict is broken JSON: handle it like any invalid plan (one more
            # attempt, then a question to the owner), not as a failed turn (review 28.12.2026).
            raw=exc.response_text
        try:plan=contract.validate(json.loads(raw))
        except (ValueError,TypeError) as exc:
            if failure is not None:
                # Q34: when the chat model cannot give a complete plan twice, ask the user
                # instead of failing the turn (1.2-rc2 benchmark: «обрежь с пятой по десятую»).
                asked=clarify_after_invalid_plan(contract,failure,str(exc))
                if asked is not None:return asked
                raise ValueError('AI не дал допустимый план: '+str(exc)) from exc
            failure=str(exc);messages.append({'role':'assistant','content':raw})
            try:rejected=json.loads(raw)
            except (ValueError,TypeError):rejected={}
            rejected_op=rejected.get('operation') if isinstance(rejected,dict) else None
            messages.append({'role':'system','content':json.dumps({
                'origin':'application_validation','user_message_unchanged':True,
                'rejected_operation':rejected_op,'error':failure,
                'available_operations':contract.available_operations(),
                'schema':contract.schema(),
                'instruction':'Исправь структуру своего ответа по схеме на исходном пользовательском поручении. '
                    'Это не запрос пользователя на исправление документов. Не меняй смысл поручения ради устранения ошибки контракта.'
                },ensure_ascii=False)});continue
        if plan.action['operation']!='inspect':return plan
        messages.append({'role':'assistant','content':raw})
        messages.append({'role':'user','content':json.dumps({'tool_result':'inspect','resources':contract.inspect(plan)},ensure_ascii=False)})
    raise ValueError('AI не завершил выбор действия после чтения контекста')


def save_turn(workspace,turn_id,**state):
    if not isinstance(turn_id,str) or len(turn_id)!=32 or any(ch not in '0123456789abcdef' for ch in turn_id):
        raise ValueError('Некорректный идентификатор реплики')
    path=Path(workspace)/'drafts'/('dialogue_turn_'+turn_id+'.json')
    old=json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
    atomic_write_json(path,{**old,**state,'turn_id':turn_id})
