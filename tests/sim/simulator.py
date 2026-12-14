"""Deterministic paired-Pico application simulator (standard library only).

Production C executes in two RTLD_LOCAL libraries, including file/function statics.
The scheduler orders core task polls, DMA bytes, host changes, and HAL checkpoints.
USB is a descriptor/report/endpoint model, not a USB wire or macOS implementation.
"""
from __future__ import annotations
import ctypes as C
import heapq
import hashlib
import itertools
import json
import pathlib
import random
import shutil
import tempfile

ROOT=pathlib.Path(__file__).resolve().parents[2]
FIELDS={'output':0,'x':1,'y':2,'buttons':3,'reboot':4,'stopped':5,'kbd_queue':6,
        'mouse_queue':7,'uart_queue':8,'hid_queue':9,'direct':10,'peer':11,'activity':12,
        'gaming':13,'zoom':14,'modifiers':15,'peer_modifiers':16,'led':17,'fw_source':18,
        'fw_address':19,'fw_dirty':20,'blinks':21,'direct_valid':22,'peer_valid':23,'last_kick':24,
        'bootloader_peer_pending':25,'bootloader_local_pending':26,'uart_dma_busy':27,
        'uart_busy':28,'fw_upgrading':29,
        'maintenance_start':130,'maintenance_ready':131,'maintenance_token':132,
        'maintenance_target':133,'maintenance_outcome':134,'maintenance_reserved':135,
        'maintenance_source_seen':136,'maintenance_source_last':137,
        'watchdog_scratch':138,'kbd_host_generation':139,
        'config_mode':50,'system_timeout':51,'border_top':52,'border_bottom':53,
        'ss_mode':30,'ss_idle':31,'ss_max':32,'ss_inactive':33,'ss_timeout':34,
        'zoom_debt':40,'zoom_overscroll':41,'zoom_pending':42,'zoom_direction':43,'zoom_deadline':44,
        'acceleration':35,'speed':36,'os':37,'led_indicator':38,'pico_led':39,
        'diagnostic_request_accepted':60,'diagnostic_poll_ready':61,'diagnostic_token':62,
        'diagnostic_outcome':63,'diagnostic_role':64,'diagnostic_major':65,'diagnostic_minor':66,
        'diagnostic_boot_session':67,'diagnostic_uptime_ms':68,'diagnostic_crc':69,'diagnostic_board_id':70,
        'diagnostic_protocol':71,'diagnostic_core_valid':72,'diagnostic_ticks':73,
        'diagnostic_core_age':74,'diagnostic_boot_observation':75,'diagnostic_progress':76,
        'diagnostic_execution':77,'diagnostic_update_phase':78,'diagnostic_received':79,
        'verify_accepted':110,'verify_ready':111,'verify_token':112,'verify_remote':113,
        'verify_transport':114,'verify_scan':115,'verify_crc':116,'verify_bytes':117,
        'verify_start':118,'verify_end':119,'verify_gen_start':120,'verify_gen_end':121,
        'verify_start_ticks':122,'verify_end_ticks':123,'verify_core_age':124,
        'verify_verdict':125,'verify_reason':126,'verify_minor':127,'verify_boot':128,'verify_metadata_crc':129,
        'history_request_accepted':80,'history_poll_ready':81,'history_borrowed':82,
        'history_token':83,'history_outcome':84,'history_role':85,'history_boot_session':86,
        'history_requested_us':87,'history_first_response_us':88,'history_sampled_us':89,
        'history_first_seq':90,'history_end_seq':91,'history_oldest_seq':92,
        'history_overwritten':93,'history_count':94,'history_gap_mask':95,
        'history_event_seq':96,'history_event_time_us':97,'history_event_value':98,
        'history_event_type':99,'history_event_a':100,'history_event_b':101,'history_event_reserved':102}
KINDS={1:'usb',2:'uart_tx',3:'led',4:'watchdog',5:'reset',6:'yield',7:'erase',8:'program',9:'checkpoint',10:'wake',11:'wait_bound',
       12:'diagnostic_request',13:'diagnostic_result',14:'history_request',
       15:'history_result',16:'history_release',17:'diagnostic_enqueue',
       18:'maintenance_request',19:'maintenance_result'}
CALLBACK=C.CFUNCTYPE(None,C.c_int,C.c_int,C.c_int,C.c_void_p,C.c_int)

class Simulation:
    def __init__(self, seed=1, library=None, quantum=250, background=True, core_order=None,
                 flash_erase_us=0, flash_program_us=0):
        self.seed=seed; self.quantum=quantum; self.background=background; self.core_order=core_order
        if not 0 <= flash_erase_us <= 100000 or not 0 <= flash_program_us <= 100000:
            raise ValueError('modeled flash duration must be between 0 and 100000 us')
        self.flash_erase_us=flash_erase_us; self.flash_program_us=flash_program_us
        self.rng=random.Random(seed); self.now=0; self.serial=itertools.count()
        self.events=[]; self.trace=[]; self.steps=[]; self.active=[]; self.error=None
        self.link=[{'delay':0,'drop':0,'xor':0,'xor_at':3,'bit_flips':[],
                    'truncate':0,'duplicate':False,'delete_byte':None,
                    'duplicate_byte':None,'delay_byte':None,
                    'drop_types':[],'drop_type_count':0} for _ in range(2)]
        self.pause_until={}; self.callbacks=[]; self.nodes=[]; self.task_ids=[]; self.schedule_count=0
        self.checkpoint_actions=[]
        self.tmp=tempfile.TemporaryDirectory(prefix='deskhop-sim-')
        libraries = list(library) if isinstance(library, (list, tuple)) else [library, library]
        if len(libraries) != 2: raise ValueError('exactly two role libraries are required')
        libraries = [pathlib.Path(item or ROOT/'build/tests/sim/node.so') for item in libraries]
        self.library_sha256=hashlib.sha256(libraries[0].read_bytes()).hexdigest()
        self.library_sha256_by_role=[hashlib.sha256(item.read_bytes()).hexdigest() for item in libraries]
        for role in range(2):
            path=pathlib.Path(self.tmp.name)/f'node-{role}.so'; shutil.copyfile(libraries[role],path)
            lib=C.CDLL(str(path), mode=C.RTLD_LOCAL)
            signatures={
                'sim_init':([C.c_uint8,CALLBACK],None),'sim_destroy':([],None),
                'sim_load_config':([],None),
                'sim_set_time':([C.c_uint64],None),'sim_get':([C.c_int,C.c_int],C.c_int64),
                'sim_set':([C.c_int,C.c_int,C.c_int64],None),'sim_task':([C.c_int],None),
                'sim_core_step':([C.c_int],None),'sim_frequency':([C.c_int],C.c_uint64),'sim_rx_byte':([C.c_uint8],None),
                'sim_task_count':([],C.c_int),'sim_task_core':([C.c_int],C.c_int),
                'sim_task_name':([C.c_int],C.c_char_p),
                'sim_host':([C.c_int,C.c_int],None),'sim_endpoint':([C.c_int,C.c_int,C.c_int],None),
                'sim_mount':([C.c_uint8,C.c_uint8,C.c_uint8,C.c_void_p,C.c_uint16],None),
                'sim_report':([C.c_uint8,C.c_uint8,C.c_void_p,C.c_uint16],None),
                'sim_vendor':([C.c_void_p,C.c_uint16],None),'sim_unmount':([C.c_uint8,C.c_uint8],None),'sim_select':([C.c_uint8],None),
                'sim_led':([C.c_uint8],None),'sim_fill':([C.c_int,C.c_int],None),
                'sim_descriptor':([C.c_int,C.c_int,C.c_void_p],C.c_int),
                'sim_watchdog':([],None),
                'sim_uart_stall':([C.c_int],None),
                'sim_uart_busy':([C.c_int],None),
                'sim_maintenance_request':([C.c_uint8,C.c_uint32],None),
                'sim_maintenance_config':([C.c_uint32],None),
                'sim_maintenance_poll':([],None),
                'sim_maintenance_complete':([C.c_uint32],None),
                'sim_maintenance_cancel':([C.c_uint32],None),
                'sim_maintenance_session':([C.c_uint64],None),
                'sim_diagnostic_request':([C.c_uint32],None),'sim_diagnostic_poll':([],None),
                'sim_history_request':([C.c_uint32,C.c_uint],None),'sim_history_poll':([],None),
                'sim_history_release':([],None),'sim_history_clear':([],None),
                'sim_history_record':([C.c_uint8,C.c_uint8,C.c_uint8,C.c_uint32],None),
                'sim_verify_prepare':([],None),'sim_verify_request':([C.c_uint32],None),
                'sim_verify_poll':([],None),'sim_verify_recheck':([],None),
                'sim_verify_assess':([C.c_uint16,C.c_uint32],None),
                'sim_verify_mutate':([C.c_uint32,C.c_uint8],None),
                'sim_verify_update_state':([C.c_uint],None),
                'sim_fw_prepare':([C.c_uint16,C.c_uint8],None),
                'sim_flash_read':([C.c_uint32,C.c_void_p,C.c_uint32],None),
                'queue_packet_try':([C.c_void_p,C.c_int,C.c_int],C.c_bool),
            }
            for name,(args,ret) in signatures.items():
                f=getattr(lib,name); f.argtypes=args; f.restype=ret
            cb=CALLBACK(lambda kind,a,b,p,n,r=role:self._callback(r,kind,a,b,p,n))
            self.callbacks.append(cb); self.nodes.append(lib); lib.sim_init(role,cb)
            self.task_ids.append({lib.sim_task_name(index).decode('ascii'): index
                                  for index in range(lib.sim_task_count())})
        # The original source tree remains runnable as a differential oracle.
        # This reports the loaded image ABI; it never changes receiver behavior.
        self.uart_protocol = int(hasattr(self.nodes[0], 'read_raw_packet'))
        if background:
            for node in range(2):
                for core in range(2): self._schedule(0,node,core,'core',[core])
                self._schedule(1000,node,2,'watchdog',[])
    def close(self):
        for lib in self.nodes: lib.sim_destroy()
        # Unload explicitly: statics start from their C initializers next scenario.
        import _ctypes
        for lib in self.nodes: _ctypes.dlclose(lib._handle)
        self.nodes=[]; self.callbacks=[]; self.tmp.cleanup()
    def __enter__(self): return self
    def __exit__(self,*args): self.close()
    def _schedule(self,at,node,core,op,args):
        priority=self.rng.getrandbits(64)
        if self.core_order is not None:
            rank=self.core_order.index(node*2+core) if core<2 else -1
            priority+=rank*(1<<64)
        heapq.heappush(self.events,(at,priority,next(self.serial),node,core,op,args))
    def _time(self,at):
        self.now=max(self.now,at)
        for node in self.nodes: node.sim_set_time(self.now)
    def _callback(self,node,kind,a,b,p,n):
        # ctypes otherwise prints and discards exceptions raised in callbacks.
        try:
            if self.error:
                if kind==6:self._time(self.now+250)
                return
            self._handle_callback(node,kind,a,b,p,n)
        except BaseException as exc:
            self.error=f'{type(exc).__name__}: {exc}'
            if kind==6:self._time(self.now+250)
    def _handle_callback(self,node,kind,a,b,p,n):
        data=C.string_at(p,n).hex() if n else ''
        item={'at':self.now,'node':node,'core':self.active[-1][1] if self.active else None,'kind':KINDS[kind],'a':a,'b':b,'data':data}
        # Every visible output/fault is retained; idle polls need not fill traces.
        if kind!=9: self.trace.append(item)
        if kind==2:
            fault=self.link[node]; payload=bytearray.fromhex(data)
            # Selective loss preserves unrelated HID/control traffic. The
            # selector reads the modeled v1 type position, not firmware state.
            packet_type = (((payload[5] & 15) << 4) | (payload[6] & 15)) \
                if len(payload) == 32 and payload[0] == 0x7e else None
            if packet_type in fault['drop_types'] and fault['drop_type_count']:
                fault['drop_type_count']-=1
                self.trace.append(dict(item,kind='fault_drop_type',a=packet_type))
                return
            if fault['drop']:
                fault['drop']-=1; self.trace.append(dict(item,kind='fault_drop')); return
            if fault['xor']:
                index=fault['xor_at']; mask=fault['xor']
                assert isinstance(index,int) and 0<=index<len(payload), 'xor_at outside frame'
                assert isinstance(mask,int) and 1<=mask<=255, 'xor mask must fit one byte'
                payload[index]^=mask; fault['xor']=0
                self.trace.append(dict(item,kind='fault_xor',a=index,b=mask,data=payload.hex()))
            if fault['bit_flips']:
                for index,bit in fault['bit_flips']:
                    assert isinstance(index,int) and 0<=index<len(payload), 'bit_flips byte outside frame'
                    assert isinstance(bit,int) and 0<=bit<8, 'bit_flips bit outside byte'
                    payload[index]^=1<<bit
                self.trace.append(dict(item,kind='fault_bits',data=payload.hex()))
                fault['bit_flips']=[]
            if fault['delete_byte'] is not None:
                index=fault['delete_byte']; assert 0<=index<len(payload), 'delete_byte outside frame'
                del payload[index]; fault['delete_byte']=None
                self.trace.append(dict(item,kind='fault_delete_byte',a=index,data=payload.hex()))
            if fault['duplicate_byte'] is not None:
                index=fault['duplicate_byte']; assert 0<=index<len(payload), 'duplicate_byte outside frame'
                payload.insert(index,payload[index]); fault['duplicate_byte']=None
                self.trace.append(dict(item,kind='fault_duplicate_byte',a=index,data=payload.hex()))
            if fault['truncate']:
                payload=payload[:fault['truncate']]; fault['truncate']=0
                self.trace.append(dict(item,kind='fault_truncate',data=payload.hex()))
            delayed=fault['delay_byte']; fault['delay_byte']=None
            if delayed is not None:
                assert 0<=delayed['index']<len(payload) and delayed['us']>=0, 'invalid delay_byte'
                self.trace.append(dict(item,kind='fault_delay_byte',a=delayed['index'],b=delayed['us'],data=payload.hex()))
            start=self.now+fault['delay']
            for idx,byte in enumerate(payload):
                # Integer ceiling of 8N1 wire serialization. DMA RX is independent.
                when=start+((idx+1)*10*1000000+3686399)//3686400
                if delayed is not None and idx==delayed['index']:when+=delayed['us']
                self._schedule(when,1-node,2,'rx',[byte])
            if fault['duplicate']:
                for idx,byte in enumerate(payload): self._schedule(start+b+3+idx*3,1-node,2,'rx',[byte])
                fault['duplicate']=False
        elif kind==11:
            self.error='firmware blocking wait exceeded 2 seconds of virtual time'
        elif kind in (7, 8):
            duration = self.flash_erase_us if kind == 7 else self.flash_program_us
            if duration:
                # A conservative local firmware blackout, not a cycle-accurate
                # SPI model: peer task cores and both UART DMA receivers keep
                # running. Defer both local task cores because this harness's
                # spinlocks cannot suspend a reentrant blocking acquisition on
                # the sibling core while the original C flash call is active.
                end = self.now + duration
                blocked = set(self.active) | {(node, 0), (node, 1)}
                while self._one(until=end, blocked=blocked): pass
                self._time(end)
        elif kind==6:
            if not self._one(until=self.now+250,blocked=set(self.active)):
                self._time(self.now+250)
        elif kind==9 and self.checkpoint_actions:
            target,op,args=self.checkpoint_actions.pop(0)
            self._invoke(target,op,args)
    def _one(self,until,blocked=frozenset()):
        held=[]; chosen=None
        while self.events and self.events[0][0]<=until:
            event=heapq.heappop(self.events)
            at,_,_,node,core,op,args=event
            if (node,core) in blocked: held.append(event); continue
            chosen=event; break
        for event in held: heapq.heappush(self.events,event)
        if chosen is None: return False
        at,_,_,node,core,op,args=chosen; self._time(at); self.schedule_count+=1
        if self.now < self.pause_until.get((node,core),0):
            self._schedule(self.pause_until[(node,core)],node,core,op,args); return True
        self.active.append((node,core))
        try:
            if op=='core':
                self.nodes[node].sim_core_step(core)
                self._schedule(self.now+self.quantum,node,core,op,args)
            elif op=='task':
                task=self.task_id(node,args[0])
                self.nodes[node].sim_task(task)
                freq=self.nodes[node].sim_frequency(task) or self.quantum
                self._schedule(self.now+freq,node,core,op,args)
            elif op=='rx':
                self.nodes[node].sim_rx_byte(args[0])
                self.trace.append({'at':self.now,'node':node,'core':2,'kind':'uart_rx','a':0,'b':0,'data':f'{args[0]:02x}'})
            elif op=='watchdog':
                self.nodes[node].sim_watchdog(); self._schedule(self.now+1000,node,core,op,args)
            else: self._invoke(node,op,args)
        finally: self.active.pop()
        if self.error: raise AssertionError(self.error)
        return True
    def advance(self,us,record=True):
        if record:self.steps.append({'op':'advance','args':[us]})
        end=self.now+us
        while self._one(end): pass
        self._time(end)
    def get(self,node,field,index=0): return self.nodes[node].sim_get(FIELDS[field],index)
    def reports(self,node=None,report_id=None):
        return [x for x in self.trace if x['kind']=='usb' and (node is None or x['node']==node)
                and (report_id is None or x['b']==report_id)]
    def descriptor(self,node,type,index=0):
        out=C.create_string_buffer(1024); n=self.nodes[node].sim_descriptor(type,index,out);return out.raw[:n]
    def flash(self,node,offset=0,length=262144):
        if offset < 0 or length < 0 or offset + length > 2*1024*1024:
            raise ValueError('flash read outside modeled device')
        out=C.create_string_buffer(length); self.nodes[node].sim_flash_read(offset,out,length)
        return out.raw
    def task_id(self,node,task):
        """Resolve a stable task name, or validate an image-local numeric index."""
        if isinstance(task,str):return self.task_ids[node][task]
        if not isinstance(task,int) or not 0<=task<self.nodes[node].sim_task_count():
            raise ValueError(f'invalid task index: {task!r}')
        return task
    def _invoke(self,node,op,args):
        lib=self.nodes[node]
        if op in ('report','mount','vendor'):
            raw=bytes.fromhex(args[-1]); data=C.create_string_buffer(raw)
            getattr(lib,'sim_'+op)(*args[:-1],data,len(raw))
        elif op=='set':lib.sim_set(FIELDS[args[0]],args[1],args[2])
        elif op=='task':lib.sim_task(self.task_id(node,args[0]))
        elif op=='fault':
            assert set(args[0])<=set(self.link[node]), 'unknown UART fault key'
            self.link[node].update(args[0])
        elif op=='packet':
            kind,hexdata,*expected=args
            raw=bytes.fromhex(hexdata); data=C.create_string_buffer(raw)
            accepted=bool(lib.queue_packet_try(data,kind,len(raw)))
            if expected:assert accepted==bool(expected[0]), f'UART queue acceptance: {accepted} != {expected[0]}'
        elif op=='pause': self.pause_until[(node,args[0])]=self.now+args[1]
        elif op=='checkpoint':self.checkpoint_actions.append(tuple(args))
        elif op=='raw':
            for b in bytes.fromhex(args[0]):lib.sim_rx_byte(b)
        else:getattr(lib,'sim_'+op)(*args)
    def do(self,node,op,*args,record=True):
        if record:self.steps.append({'node':node,'op':op,'args':list(args)})
        # Peripheral input and UART handling run on core1; host SET_REPORT on core0.
        core=self.nodes[node].sim_task_core(self.task_id(node,args[0])) if op=='task' else (0 if op in ('host','led','endpoint','vendor','diagnostic_request','diagnostic_poll','history_request','history_poll','history_release','verify_request','verify_poll','verify_assess','verify_recheck','maintenance_request','maintenance_config','maintenance_poll','maintenance_complete','maintenance_cancel','maintenance_session') else 1)
        self.active.append((node,core))
        try:self._invoke(node,op,list(args))
        finally:self.active.pop()
        if self.error: raise AssertionError(self.error)
    def expect(self,node,field,value,index=0):
        step={'op':'expect','node':node,'args':[field,index,value]}; self.steps.append(step)
        actual=self.get(node,field,index)
        assert actual==value,f'{field}[{index}] on {node}: expected {value}, got {actual} at {self.now} us'
    def expect_report(self,node,report_id,hexdata):
        self.steps.append({'op':'expect_report','node':node,'args':[report_id,hexdata]})
        reports=self.reports(node,report_id)
        assert reports and reports[-1]['data']==hexdata,f'host {node} ID {report_id}: expected {hexdata}, got {reports[-1:]}'
    def check(self,predicate,*args):
        self.steps.append({'op':'check','args':[predicate,*args]})
        if predicate=='key_absent':
            key,=args
            ok=all(key not in bytes.fromhex(r['data'])[2:] for r in self.reports(report_id=1))
        elif predicate=='range':
            node,field,index,lo,hi=args;ok=lo<=self.get(node,field,index)<=hi
        elif predicate=='time_range':
            lo,hi=args;ok=lo<=self.now<=hi
        elif predicate=='usb_count':
            node,report_id,count=args;ok=len(self.reports(node,report_id))==count
        elif predicate=='reset_count':
            node,reason,disable_mask,count=args
            ok=sum(x['kind']=='reset' and x['node']==node
                   and x['a']==reason and x['b']==disable_mask for x in self.trace)==count
        elif predicate=='event_count':
            node,kind,count=args
            ok=sum(x['kind']==kind and x['node']==node for x in self.trace)==count
        elif predicate=='diagnostic_pacing':
            node, interval=args
            attempts=[x['at'] for x in self.trace
                      if x['kind']=='diagnostic_enqueue' and x['node']==node]
            ok=bool(attempts) and all(right-left >= interval
                                     for left,right in zip(attempts,attempts[1:]))
        elif predicate=='usb_bytes':
            node,report_id,index,offset,hexdata=args
            reports=self.reports(node,report_id);expected=bytes.fromhex(hexdata)
            ok=(-len(reports)<=index<len(reports) and offset>=0
                and bytes.fromhex(reports[index]['data'])[offset:offset+len(expected)]==expected)
        else:raise ValueError('unknown predicate '+predicate)
        assert ok,f'predicate {predicate} failed: {args}'
    def save(self,path,reason=''):
        pathlib.Path(path).parent.mkdir(parents=True,exist_ok=True)
        pathlib.Path(path).write_text(json.dumps({'schema':1,'seed':self.seed,'quantum':self.quantum,
            'background':self.background,'core_order':self.core_order,'library_sha256':self.library_sha256,
            'flash_erase_us':self.flash_erase_us,'flash_program_us':self.flash_program_us,
            'library_sha256_by_role':self.library_sha256_by_role,'steps':self.steps,'failure':reason,'trace':self.trace},indent=2)+'\n')
    def replay(self,steps):
        for s in steps:
            op=s['op']; args=s['args']
            if op=='advance':self.advance(*args)
            elif op=='expect':self.expect(s['node'],args[0],args[2],args[1])
            elif op=='expect_report':self.expect_report(s['node'],*args)
            elif op=='check':self.check(*args)
            else:self.do(s['node'],op,*args)
