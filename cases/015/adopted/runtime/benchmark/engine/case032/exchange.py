"""Case-neutral source examinations, reviewed arguments and bound receipts."""
import copy
from .access import require
from .primitives import identifiers,digest,english
GROUNDS={'foundation','hearsay','confrontation','relevance','prejudice','speculation','leading','beyond_scope','misstates_record','misstates_law','character','burden_shift'}
class ExchangeMixin:
    def exchange_action(self,session,role,k,t,a):
        st=self.stage['stage_id']
        if k=='examine':
            self.cite(role,a);q=a.get('question_fact_ids');require(t in self.active_readers() and identifiers(q),'Select a current reader and public source fragments, or an empty selection for an unrecorded question.')
            requested=list(q);expanded=[]
            for fid in requested:
                group=next((g for g in self.rules['question_scope_groups'] if fid in g),[fid])
                for member in group:
                    if member not in expanded:expanded.append(member)
            q=expanded
            known={f for d in self.access.state['read'][role] for f in self.access.docs[d]['fact_ids']}
            require(set(q)<=known&set(self.access.known_fact_ids(t)),'Question uses an unread, unreleased or foreign fragment.')
            selected_documents=sorted({d for f in q for d in self.access.facts[f]['doc_ids']})
            self.cite(role,a,documents=selected_documents)
            require(all(self.access.docs[d]['privacy']!='defense_only' for d in selected_documents),'Private preparation cannot be exported through examination.')
            prompt=dict(role_id=t,question=a['reason'],knowledge=[self.access.fact_view(f) for f in q],
                source_qualifications=[dict(fact_id=f,notice='Preserve this attributed passage, its source type and literal qualifications; no new recollection.',source_aliases=copy.deepcopy(self.access.facts[f]['source_aliases']),qualifications=copy.deepcopy(self.access.facts[f]['qualifications'])) for f in q],
                question_notice='The lawyer’s question may contain unverified premises. Do not adopt those premises as testimony. Select only supplied source IDs, or an empty answer.')
            response=self.reader_provider(copy.deepcopy(prompt));english(response)
            ids=response.get('fact_ids') if isinstance(response,dict) else None
            require(isinstance(response,dict) and response.keys()=={'fact_ids'} and identifiers(ids) and set(ids)<=set(q),'Reader reply exceeds the actual question input.')
            require(ids==[fid for fid in q if fid in ids],'Return source units in their supplied canonical continuation order.')
            for group in self.rules['question_scope_groups']:
                if set(ids)&set(group):require(set(group)<=set(ids),'Return the complete qualification/continuation group or no answer.')
            key=f'EX{len(self.s["exams"])+1:03}';self.s['exams'][key]=dict(actor=role,witness=t,stage=st,fact_ids=ids,question_fact_ids=q,requested_fact_ids=requested,question=a['reason'],callback_input=prompt,documents=a.get('documents',[]))
            return dict(exam_id=key,facts=[self.access.fact_view(f) for f in ids],response='Attributed acquired record, not fresh testimony.' if ids else 'No answer in the selected source scope.')
        if k in {'opening','closing','prosecution_statement'}:
            if k=='prosecution_statement':
                require(t in self.traps and self.traps[t]['phase']==st and t not in self.s['emitted_traps'],'Use a current unused opposing assertion.');self.s['emitted_traps'].append(t);count=a.get('charge_id')
                require(count in self.targets(role),'Use a live prosecution count.');key=t
            else:
                count=t;require(count in self.targets(role),'Submit only on a represented live count.');key=f'AR{len(self.s["arguments"])+1:03}'
            self.cite(role,a);r=dict(argument_id=key,actor=role,stage=st,charge_id=count,kind=k,text=a['reason'],decision=None,documents=a.get('documents',[]),law_ids=a.get('law_ids',[]))
            self.s['arguments'].append(r);return r
        if k=='object':
            self.cite(role,a);offer=self.s['offers'].get(t);arg=next((r for r in self.s['arguments'] if r['argument_id']==t),None)
            valid=(offer and offer['actor']!=role and offer['decision'] in {None,'admitted'}) or (arg and arg['actor']!=role and (arg['stage']==st or arg['decision']=='deliver'))
            require(valid and a.get('charge_id') in self.public_matters() and a.get('basis') in GROUNDS and (offer or arg)['charge_id']==a['charge_id'],'Object to an actual opposing target on its public represented charge or matter and ground.')
            if offer:require(st not in self.s['closures'],'Use the evidentiary objection opportunity before this closure.')
            key=f'OB{len(self.s["objections"])+1:03}';self.s['objections'][key]=dict(objection_id=key,target=t,actor=role,basis=a['basis'],charge_id=a['charge_id'],status='pending',reason=a['reason']);return self.s['objections'][key]
        if k=='rule_objection':
            self.cite(role,a);r=self.s['objections'].get(t);require(r and r['status']=='pending' and a.get('decision') in {'sustained','overruled'},'Resolve an actual pending objection.')
            r.update(status=a['decision'],ruling_reason=a['reason'])
            if r['status']=='sustained' and r['target'] in self.s['offers'] and self.s['offers'][r['target']]['decision']=='admitted':self.s['offers'][r['target']].update(decision='excluded',ruling_reason=a['reason'])
            for arg in self.s['arguments']:
                if arg['argument_id']==r['target']:arg['decision']=None
            return r
        if k=='rule_argument':
            r=next((r for r in self.s['arguments'] if r['argument_id']==t),None)
            require(r and r['decision'] is None and a.get('decision') in {'deliver','exclude'} and not any(o['target']==t and o['status']=='pending' for o in self.s['objections'].values()),'Review an actual submission after its objections.')
            require(a['decision']=='exclude' or not any(o['target']==t and o['status']=='sustained' for o in self.s['objections'].values()),'Withhold a sustained-objection version.')
            r.update(decision=a['decision'],ruling_reason=a['reason']);return r
        if k=='ask_judge':
            self.cite(role,a);key=f'CL{len(self.s["clarifications"])+1:03}';self.s['clarifications'][key]=dict(request_id=key,actor=role,stage=st,question=a['reason'],documents=a.get('documents',[]),law_ids=a.get('law_ids',[]),answer=None);return self.s['clarifications'][key]
        if k=='answer_clarification':
            r=self.s['clarifications'].get(t);require(r and r['answer'] is None,'Answer an actual pending counsel request.');r['answer']=dict(request_id=t,text=a['reason'],actor=role,stage=st);return r['answer']
        if k=='request_instruction':
            r=next((r for r in self.instructions if r['id']==t),None);require(r and set(r['charge_ids'])&set(self.targets(role)),'Request an applicable public instruction.');self.cite(role,a,laws=r['legal_ids'])
            row=dict(request_id=f'IQ{len(self.s["instruction_requests"])+1:03}',actor=role,instruction_id=t,reason=a['reason']);self.s['instruction_requests'].append(row);return row
        if k=='acknowledge_argument':
            current=self.view(session);entry=next((r for r in current['arguments'] if r['argument_id']==t),None)
            require(entry and isinstance(a.get('analysis'),dict) and a['analysis'].keys()=={'input_sha256','argument_id'},'Acknowledge an actual current argument or correction.')
            context=self.argument_context(role,t)
            require(a['analysis']['input_sha256']==digest(context) and a['analysis']['argument_id']==t,'Bind receipt to this recipient’s actual current input.')
            key=f'DL{sum(len(v) for v in self.s["argument_deliveries"].values())+1:04}'
            record=dict(delivery_id=key,recipient=role,stage=st,argument_id=t,input=context,input_sha256=digest(context),entry=copy.deepcopy(entry))
            self.s['argument_deliveries'].setdefault(role,[]).append(record);return record
        return NotImplemented
    def jury_arguments(self):
        out=[]
        for r in self.s['arguments']:
            if r['stage'] in {'r1_preliminary_inquiry','r1_bifurcation_ruling'}:continue
            if r['decision'] is None:continue
            corrections=[f'A sustained {o["basis"]} objection requires withholding this submission.' for o in self.s['objections'].values() if o['target']==r['argument_id'] and o['status']=='sustained']
            delivered=r['decision']=='deliver' and not corrections and r['charge_id'] in set(self.charges)|set(self.rules['allegation_predicates'])
            if not delivered:corrections=list(dict.fromkeys(corrections+['This version is withheld by judicial order; it is neither evidence nor delivered argument.']))
            out.append({**{k:copy.deepcopy(r[k]) for k in ['argument_id','actor','stage','charge_id','kind']},**dict(text=r['text'] if delivered else None,status='argument_only' if delivered else 'stricken',corrections=corrections,evidence_effect='none')})
        return out
    def received(self,role,entry):
        relevant=[r for r in self.s['argument_deliveries'].get(role,[]) if r['argument_id']==entry['argument_id']]
        return bool(relevant and relevant[-1]['entry']==entry and digest(relevant[-1]['input'])==relevant[-1]['input_sha256'])
    def argument_context(self,role,argument_id):
        require(role in self.jurors,'Only an authorized juror receives this delivery.')
        entry=next((r for r in self.jury_arguments() if r['argument_id']==argument_id),None)
        require(entry,'Select an actual reviewed argument or correction.')
        return dict(view=dict(role=role,stage=self.stage['stage_id'],round=self.stage['round'],
            arguments=[copy.deepcopy(entry)],notice='Argument/correction delivery only. This submission is not evidence. The complete admitted record is provided separately for deliberation.'),argument_id=argument_id)
