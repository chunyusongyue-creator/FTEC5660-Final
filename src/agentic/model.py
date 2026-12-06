"""Actual DeepSeek tool-calling client. No synthetic LLM output or silent fallback."""
from __future__ import annotations
import json, os
from .tools import SPECS,ToolRegistry

class DeepSeek:
    def __init__(self):
        from dotenv import load_dotenv
        from .store import ROOT
        load_dotenv(ROOT/'.env')
        key=os.getenv('DEEPSEEK_API_KEY','').strip()
        if not key:raise RuntimeError('DEEPSEEK_API_KEY missing; choose offline mode for transparent deterministic demo')
        from openai import OpenAI
        self.client=OpenAI(api_key=key,base_url=os.getenv('DEEPSEEK_BASE_URL','https://api.deepseek.com'),
                          timeout=45.0,max_retries=1)
        self.model=os.getenv('DEEPSEEK_MODEL','deepseek-flash')
        self.tokens=0;self.requests=0
    def call(self,messages,tools=None,response_format=None):
        kwargs={'model':self.model,'messages':messages,'max_tokens':1250,'temperature':0.1,
                'extra_body':{'thinking':{'type':'disabled'}}}
        if tools:kwargs.update(tools=tools,tool_choice='auto')
        if response_format:kwargs['response_format']={'type':'json_object'}
        answer=self.client.chat.completions.create(**kwargs)
        self.requests+=1
        self.tokens+=getattr(answer.usage,'total_tokens',0) or 0
        return answer.choices[0].message
    def json(self,system,user):
        out=self.call([{'role':'system','content':system+'\nReturn one valid JSON object. No Markdown.'},
                       {'role':'user','content':user}],response_format=True)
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
