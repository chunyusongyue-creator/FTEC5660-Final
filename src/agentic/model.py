"""Actual DeepSeek tool-calling client. No synthetic LLM output or silent fallback."""
from __future__ import annotations
import json, os
from .tools import SPECS,ToolRegistry

class DeepSeek:
    def __init__(self, max_retries=None):
        from dotenv import load_dotenv
        from .store import ROOT
        load_dotenv(ROOT/'.env')
        key=os.getenv('DEEPSEEK_API_KEY','').strip()
        if not key:raise RuntimeError('DEEPSEEK_API_KEY missing; choose offline mode for transparent deterministic demo')
        from openai import OpenAI
        try:
            timeout = float(os.getenv('DEEPSEEK_TIMEOUT', '45'))
        except (TypeError, ValueError):
            timeout = 45.0
        sdk_retries = 1 if max_retries is None else max(0, int(max_retries))
        self.client=OpenAI(api_key=key,base_url=os.getenv('DEEPSEEK_BASE_URL','https://api.deepseek.com'),
                          timeout=timeout,max_retries=sdk_retries)
        self.model=os.getenv('DEEPSEEK_MODEL','deepseek-flash')
        self.tokens=0;self.requests=0
        self.usage_available=False;self.usage_records=0;self.usage_missing=0
        self.last_request=None;self.last_raw_response=None;self.last_response=None
        self.last_response_id=None;self.last_response_model=None
        self.last_finish_reason=None;self.last_usage=None;self.last_reasoning_chars=0
        self.call_log=[]
    def call(self,messages,tools=None,response_format=None,max_tokens=None):
        output_budget = 1250 if max_tokens is None else int(max_tokens)
        if output_budget <= 0:
            raise ValueError('max_tokens must be a positive integer')
        kwargs={'model':self.model,'messages':messages,'max_tokens':output_budget,'temperature':0.1,
                'extra_body':{'thinking':{'type':'disabled'}}}
        if tools:kwargs.update(tools=tools,tool_choice='auto')
        if response_format:kwargs['response_format']={'type':'json_object'}
        answer=self.client.chat.completions.create(**kwargs)
        self.requests+=1
        usage=getattr(answer,'usage',None)
        if usage is None:
            self.usage_missing+=1
        else:
            total=getattr(usage,'total_tokens',None)
            if total is None:
                total=(getattr(usage,'prompt_tokens',0) or 0)+(getattr(usage,'completion_tokens',0) or 0)
            self.tokens+=int(total or 0)
            self.usage_available=True
            self.usage_records+=1
        message=answer.choices[0].message
        self.last_request={'model':kwargs['model'],'messages':messages,
                            'tools':tools,'response_format':response_format,
                            'max_tokens':output_budget}
        self.last_raw_response=message.content or ''
        self.last_response_id=getattr(answer,'id',None)
        self.last_response_model=getattr(answer,'model',None)
        self.last_finish_reason=getattr(answer.choices[0],'finish_reason',None)
        reasoning=getattr(message,'reasoning_content',None)
        self.last_reasoning_chars=len(reasoning) if isinstance(reasoning,str) else 0
        self.last_usage=(usage.model_dump() if hasattr(usage,'model_dump') else
                         (dict(usage) if isinstance(usage,dict) else None))
        try:
            self.last_response=answer.model_dump()
        except Exception:
            self.last_response=None
        self.call_log.append({'request':self.last_request,'raw_response':self.last_raw_response,
                              'response_id':self.last_response_id,
                              'response_model':self.last_response_model,
                              'finish_reason':self.last_finish_reason,
                              'reasoning_chars':self.last_reasoning_chars,
                              'usage':self.last_usage})
        self.call_log=self.call_log[-12:]
        return message
    def json(self,system,user,max_tokens=None):
        out=self.call([{'role':'system','content':system+'\nReturn one valid JSON object. No Markdown.'},
                       {'role':'user','content':user}],response_format=True,
                     max_tokens=max_tokens)
        try:
            parsed=json.loads(out.content or '{}')
            return parsed if isinstance(parsed,dict) else {'note':str(parsed)}
        except (TypeError,ValueError):return {'note':(out.content or '')[:1000], 'parse_warning':True}
    def tool_investigate(self,system,user,registry:ToolRegistry,max_calls=5):
        msgs=[{'role':'system','content':system},{'role':'user','content':user}]
        used=[];notes=[]
        for _ in range(max_calls+1):
            out=self.call(msgs,tools=SPECS)
            calls=getattr(out,'tool_calls',None) or []
            if not calls:
                notes.append((out.content or '')[:1500]);break
            # Tool-call messages must be paired with matching tool messages immediately.
            msgs.append({'role':'assistant','content':out.content or '',
                         'tool_calls':[{'id':c.id,'type':'function','function':{'name':c.function.name,'arguments':c.function.arguments}} for c in calls]})
            for c in calls:
                try:
                    args=json.loads(c.function.arguments)
                    value=registry.call(c.function.name,args)
                    used.append({'name':c.function.name,'args':args,'status':'OK'})
                    # Avoid sending huge raw PDF text or entire database arrays to provider.
                    msg=json.dumps(value,ensure_ascii=False,default=str)[:8500]
                except Exception as exc:
                    used.append({'name':c.function.name,'status':'ERROR','error':str(exc)[:200]})
                    msg=json.dumps({'error':str(exc)[:300]},ensure_ascii=False)
                msgs.append({'role':'tool','tool_call_id':c.id,'content':msg})
            if len(used)>=max_calls:break
        return {'calls':used,'notes':notes}
