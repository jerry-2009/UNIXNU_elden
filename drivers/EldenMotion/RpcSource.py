"""Derive fixed scalar FastRPC/listener code with explicit Gen4 provider gates.

No donor native MMIO, fixed address, context-bank guesses or empty-pack success.
Every change has one exact original anchor and a recorded reason.
"""
from pathlib import Path
import hashlib,json,re
HERE=Path(__file__).resolve().parent
def derive():
    record=json.loads((HERE/'rpc-source.json').read_text());data={}
    for row in record['files']:
        b=(HERE/'upstream'/row['file']).read_bytes()
        if len(b)!=row['bytes'] or hashlib.sha256(b).hexdigest()!=row['sha256']:raise ValueError('RPC source changed: '+row['path'])
        data[row['file']]=b.decode()
    out={}
    for src,dest in [('PaganiSensorsRpc.c','RpcCore.c'),('PaganiSensorsRpc.h','RpcPrivate.h'),
                     ('PaganiSensorsPack.c','RpcPack.c'),('PaganiSensorsPack.h','RpcPack.h'),('PaganiSensorsText.h','RpcText.h')]:
        t=data[src].replace('"SensorsRpc.h"','"RpcPrivate.h"').replace('"SensorsPack.h"','"RpcPack.h"').replace('"SensorsText.h"','"RpcText.h"')
        t=re.sub(r'\bssr_', 'elden_sensor_rpc_',t);t=re.sub(r'\bssp_', 'elden_sensor_pack_',t);t=re.sub(r'\bsnt_', 'elden_sensor_text_',t)
        t=t.replace('SENSORS_RPC_H','ELDEN_RPC_PRIVATE_H').replace('SENSORS_PACK_H','ELDEN_RPC_PACK_H').replace('SENSORS_TEXT_H','ELDEN_RPC_TEXT_H')
        out[dest]=t
    deltas=[]
    def patch(name,before,after,why):
        if out[name].count(before)!=1:raise ValueError('RPC anchor differs: '+why)
        out[name]=out[name].replace(before,after);deltas.append({'file':name,'reason':why})
    patch('RpcPrivate.h','#define SSR_CONTEXT_BANK 4u', '#define SSR_CONTEXT_BANK_SOURCE_ONLY 4u','no production default session')
    patch('RpcPrivate.h','#define SSR_ARENA_BYTES 0x800000u','#define SSR_ARENA_BYTES_SOURCE_ONLY 0x800000u','no production fixed arena')
    patch('RpcPrivate.h','#define SSR_LIBRARY_PATH "/vendor/dsp/adsp;/vendor/dsp;/vendor/lib/rfsa/adsp;/odm/lib/rfsa/adsp;/vendor/dsp/sensors"',
          '#define SSR_LIBRARY_PATH ""','actual OEM library path required')
    patch('RpcPrivate.h','#define SSR_LIBRARY_PATH_FILE "/.pagani/library_path"','#define SSR_LIBRARY_PATH_FILE "/.elden/library_path"','owned private library path metadata')
    patch('RpcPrivate.h','    uint32_t bank;                     /* the context bank (SSR_CONTEXT_BANK; Linux takes the first free one, so 3 is worth a try too) */',
          '    uint32_t bank; /* actual FastRPC session tag from reg3..8; NOT an apps-SMMU hardware context bank */','session tag distinguished from hardware CB')
    patch('RpcPrivate.h','    uint64_t arena_pa;                 /* physical, below 4 GiB */',
          '    uint64_t arena_pa; /* actual owned contiguous DMA IOVA below4GiB; not a fixed physical RAM address */','actual mapped IOVA semantics')
    patch('RpcPrivate.h','    void *(*alloc)(void *context, uint32_t bytes);',
          '''    void *(*alloc)(void *context, uint32_t bytes);
    /* Required real owner/epoch/route and stop gate; must be nonsleeping.
     *1only while same session permits these accesses,0closes the service. */
    int (*live)(void *context);
    /* The original shared transport reserves an opaque non-reused wire ctx;
     * low4bits are the source-qualified sensors PD2.0only on reservation. */
    int (*reserve_cookie)(void *context,uint64_t *wire_ctx);
    /* Actual response fences this one request; absent reply retains memory. */
    int (*complete_cookie)(void *context,uint64_t wire_ctx);''','actual lifetime/cookie provider contract')
    patch('RpcPrivate.h','    volatile int32_t response_value;',
          '''    volatile int32_t response_value;
    struct {uint64_t ctx;int32_t value;} reply[8];
    volatile uint32_t reply_head,reply_tail,reply_overflow;''','coherent bounded reply mailbox')
    start=out['RpcCore.c'].index('void elden_sensor_rpc_core_receive(')
    end=out['RpcCore.c'].index('\n/* ---- one invoke ---- */',start)
    original=out['RpcCore.c'][start:end]
    patch('RpcCore.c',original,'''void elden_sensor_rpc_core_receive(SsrCore *c,const uint8_t *data,uint32_t length)
{
    if(!c||!data||length<12||length>64)return;
    /* Sole original DSP callback is the producer. Release head commits the
     * ctx/value pair together; the worker never reads mixed responses. */
    uint32_t head=__atomic_load_n(&c->reply_head,__ATOMIC_RELAXED),tail=__atomic_load_n(&c->reply_tail,__ATOMIC_ACQUIRE);
    if(head-tail>=8){__atomic_store_n(&c->reply_overflow,1u,__ATOMIC_RELEASE);return;}
    c->reply[head%8].ctx=get64(data);c->reply[head%8].value=(int32_t)get32(data+8);
    __atomic_store_n(&c->reply_head,head+1,__ATOMIC_RELEASE);
}
''','replace split-atomic ctx/status with coherent reply ledger')
    patch('RpcCore.c','    c->next_id = c->next_id >= 255 ? 1 : c->next_id + 1;\n    const uint64_t ctx = (uint64_t)c->next_id << 8 | SSR_PD_SENSORS;',
          '''    if(!c->ops->live(CTX))return InvokeLink;
    uint64_t ctx=0;
    if(c->ops->reserve_cookie(CTX,&ctx)||!ctx||(ctx&15)!=SSR_PD_SENSORS||!(ctx>>4))return InvokeRefused;''',
          'real transport cookie reservation instead of reused donor counter')
    patch('RpcCore.c','    uint32_t seen = __atomic_load_n(&c->responses, __ATOMIC_ACQUIRE);','    uint32_t seen = __atomic_load_n(&c->reply_tail, __ATOMIC_RELAXED);','worker reply ledger cursor')
    patch('RpcCore.c','''        const uint32_t responses = __atomic_load_n(&c->responses, __ATOMIC_ACQUIRE);
        if (responses != seen) {
            seen = responses;
            if (__atomic_load_n(&c->response_ctx, __ATOMIC_ACQUIRE) == ctx) {
                *value = __atomic_load_n(&c->response_value, __ATOMIC_ACQUIRE);
                return InvokeOk;
            }
            c->stray++;
            continue;
        }''','''        if(!c->ops->live(CTX)||__atomic_load_n(&c->reply_overflow,__ATOMIC_ACQUIRE))return InvokeLink;
        const uint32_t head=__atomic_load_n(&c->reply_head,__ATOMIC_ACQUIRE);
        if(head!=seen){
            uint64_t actual=c->reply[seen%8].ctx;int32_t result=c->reply[seen%8].value;
            seen++;__atomic_store_n(&c->reply_tail,seen,__ATOMIC_RELEASE);
            if(actual==ctx){
                if(c->ops->complete_cookie(CTX,ctx))return InvokeLink;
                *value=result;return InvokeOk;
            }
            c->stray++;continue;
        }''','coherent matching reply before completed/fenced cookie')
    patch('RpcCore.c','        const uint64_t waited = now(c) - since;',
          '        const uint64_t current=now(c);if(current<since)return InvokeLink;\n        const uint64_t waited=current-since;','clock rollback closes active invoke')
    patch('RpcCore.c','            if (waited >= timeout_ms) return InvokeTimeout;',
          '            if(waited>=timeout_ms){c->phase=PhaseStopped;c->status.stage=-SsrStChannel;c->status.error=-110;return InvokeLink;}','unanswered DMA request cannot reuse arena on timeout')
    patch('RpcCore.c','    if (c->ops->send(CTX, message, sizeof message)) return InvokeRefused;',
          '    if (c->ops->send(CTX, message, sizeof message)) return InvokeLink; /* reserved cookie/memory retained until reset */','uncertain queued send cannot reuse memory')
    patch('RpcPrivate.h','    void (*publish)(void *context);',
          '    int (*publish)(void *context); /* actual lease/cache visibility; errors propagate */','memory publication error propagation')
    patch('RpcCore.c','    if (c->ops->publish) c->ops->publish(CTX);',
          '    if(c->ops->publish(CTX))return InvokeLink;','no DMA send before actual memory visibility')
    patch('RpcCore.c','    c->pack.count = 0;',
          '    c->pack.count = 0;\n    c->phase=PhaseStopped;c->status.stage=-SsrStPack;c->status.error=-74;','missing/bad pack never becomes ready')
    patch('RpcCore.c','    const int override = elden_sensor_pack_find(&c->pack, SSR_LIBRARY_PATH_FILE);',
          '''    const int registry=elden_sensor_pack_find(&c->pack,"/mnt/vendor/persist/sensors");
    const int configuration=elden_sensor_pack_find(&c->pack,"/vendor/etc/sensors");
    if(registry<0||configuration<0)return empty_pack(c,"actual OEM registry/config missing");
    SspEntry root;elden_sensor_pack_entry(&c->pack,(uint32_t)registry,&root);
    if(!(root.flags&SSP_DIRECTORY))return empty_pack(c,"registry is not a directory");
    elden_sensor_pack_entry(&c->pack,(uint32_t)configuration,&root);
    if(!(root.flags&SSP_DIRECTORY))return empty_pack(c,"configuration is not a directory");
    const int override=elden_sensor_pack_find(&c->pack,SSR_LIBRARY_PATH_FILE);
    if(override<0)return empty_pack(c,"actual OEM library path missing");''','actual registry/config/library path mandatory')
    patch('RpcCore.c','    if (ordinary(c)) {\n        begin(c, &t, "pack");',
          '''    if(!c->library_path[0])return empty_pack(c,"empty actual library path");
    for(uint32_t at=0;c->library_path[at];){
        uint32_t start=at;while(c->library_path[at]&&c->library_path[at]!=';')at++;
        char path[SSP_PATH];uint32_t len=at-start;
        if(!len||elden_sensor_pack_path(c->library_path+start,len,path,sizeof path)!=(int)len)
            return empty_pack(c,"noncanonical actual library path");
        for(uint32_t i=0;i<len;i++)if(path[i]!=c->library_path[start+i])return empty_pack(c,"library path alias");
        if(c->library_path[at]){at++;if(!c->library_path[at])return empty_pack(c,"empty library directory");}
    }
    if (ordinary(c)) {
        begin(c, &t, "pack");''','no empty/donor/noncanonical path fallback')
    patch('RpcCore.c','        elden_sensor_pack_entry(&c->pack, (uint32_t)override, &e);\n        if (e.size && e.size < sizeof c->library_path && !c->ops->pack_read(CTX, e.offset, c->library_path, (uint32_t)e.size)) {',
          '''        elden_sensor_pack_entry(&c->pack,(uint32_t)override,&e);
        if(e.flags&SSP_DIRECTORY)return empty_pack(c,"library path is a directory");
        if (e.size && e.size < sizeof c->library_path && !c->ops->pack_read(CTX,e.offset,c->library_path,(uint32_t)e.size)) {
            for(uint32_t i=0;i<e.size;i++)if(!c->library_path[i]||((uint8_t)c->library_path[i]<32&&!(i+1==e.size&&c->library_path[i]=='\\n')))
                return empty_pack(c,"library path has hidden bytes");''','library path directory/NUL/control suffix refused')
    patch('RpcCore.c','    const uint64_t length = (asked + kPage - 1) & ~(uint64_t)(kPage - 1);',
          '    if(asked>UINT64_MAX-(kPage-1))return SSR_ENOMEMORY;\n    const uint64_t length = (asked + kPage - 1) & ~(uint64_t)(kPage - 1);','heap page round overflow')
    patch('RpcCore.c','    if (!(rflags & kAddPages) || !length || length > heap - c->heap_used) {',
          '    if (!(rflags & kAddPages) || !length || c->heap_used>heap || length > heap - c->heap_used) {','heap range underflow')
    patch('RpcCore.c','        if (length - at < 4 || at > length) return SSR_EBADPARM;',
          '        if (at > length || length - at < 4) return SSR_EBADPARM;','input bounds before subtraction')
    patch('RpcCore.c','    c->out_length = written;\n    if (k->method == kExtended) {',
          '    if(at!=length)return SSR_EBADPARM;\n    c->out_length = written;\n    if (k->method == kExtended) {','no undeclared call-blob tail')
    patch('RpcCore.c','    case 2: case 14: case 17: case 18: case 23:   /* fflush, clearerr, setenv, unsetenv, fsync */\n        return SSR_OK;',
          '    case 2: case 14: case 23: return SSR_OK; /* readonly fflush/clearerr/fsync */\n    case 17: case 18: return SSR_EUNSUPPORTED; /* no fake environment writes */','read-only environment mutation refusal')
    patch('RpcCore.c','        const int error = c->ops->prepare ? c->ops->prepare(CTX) : 0;',
          '        const int error = c->ops->prepare(CTX);','mandatory actual mapping provider')
    patch('RpcCore.c','    c->phase = PhaseChannel;\n    c->result = -1;',
          '''    c->phase=PhaseChannel;c->result=-1;
    if(!ops||!config||!ops->now_ms||!ops->send||!ops->wait||!ops->publish||!ops->prepare||
       !ops->pack_size||!ops->pack_read||!ops->alloc||!ops->live||!ops->reserve_cookie||!ops->complete_cookie||
       !config->arena||!config->bounce||config->arena_size<=SSR_CALL_BYTES||config->arena_size>0x4000000u||
       (config->arena_size&0xfff)||
       !config->arena_pa||(config->arena_pa&0xfff)||config->arena_pa>UINT64_C(0x100000000)-config->arena_size||
       config->bank<3||config->bank>8||!config->process){c->phase=PhaseStopped;c->status.stage=-SsrStSmmu;c->status.error=-22;return;}''',
          'required callbacks/owned DMA IOVA/session geometry before access')
    patch('RpcCore.c','    c->ops = ops;\n    c->cfg = *config;',
          '    c->phase=PhaseStopped;c->status.stage=-SsrStSmmu;c->status.error=-22;\n    if(!ops||!config)return;\n    c->ops = ops;\n    c->cfg = *config;','null config refused before dereference')
    patch('RpcCore.c','    c->started_ms = now(c);',
          '    c->status.stage=0;c->status.error=0;\n    c->started_ms = now(c);','valid initialization clears precondition refusal')
    patch('RpcCore.c','    uint8_t *b = (uint8_t *)c;\n    for (uint32_t i = 0; i < sizeof *c; ++i) b[i] = 0;',
          '    if(!c)return;\n    uint8_t *b = (uint8_t *)c;\n    for (uint32_t i = 0; i < sizeof *c; ++i) b[i] = 0;','null core init refusal')
    patch('RpcCore.c','    return b->n > 0 && b->n < SSP_PATH * 4 && b->p[b->n - 1] == 0;',
          '    if(!b->p||!b->n||b->n>=SSP_PATH*4||b->p[b->n-1])return 0;\n    for(uint32_t i=0;i+1<b->n;i++)if(!b->p[i])return 0;\n    return 1;','no embedded NUL in string arguments')
    patch('RpcCore.c','    if (k->method == kUnmapMethod) return SSR_OK;     /* the pages stay the DSP\'s until reboot */',
          '    if (k->method == kUnmapMethod) return SSR_EUNSUPPORTED; /* no unproved live unmap/heap reuse */','no fake successful heap unmap')
    patch('RpcCore.c','    put64(k->out[0].p, 0);\n    put64(k->out[0].p + 8, get64(a + kPrimOut) & 0xffffffffu);',
          '''    uint64_t remote=get64(a+kPrimOut);
    if(remote>UINT32_MAX)return SSR_EBADSIZE;
    put64(k->out[0].p,0);put64(k->out[0].p+8,remote);''','DSP32bit address overflow refuses instead of truncates')
    patch('RpcCore.c','    if (base < 0 || base + offset < 0) return SSR_EFAILED;',
          '    if(base<0||(offset>0&&base>INT64_MAX-offset)||base+offset<0)return SSR_EFAILED;','file seek signed overflow')
    patch('RpcCore.c','    for (uint32_t done = 0; done < n;) {',
          '    for (uint32_t done = 0; done < n;) {\n        if(!c->ops->live(CTX))return SSR_EINTERRUPTED;','read chunk observes actual stop')
    # SSCPACK1 remains compatible, while all geometry and path spelling are
    # validated before the pack becomes visible. Raw file hashes are separate.
    patch('RpcPack.c','    if (out->total < (uint64_t)SSP_HEADER + elden_sensor_pack_table_bytes(out)) return -1;',
          '    if (out->total < (uint64_t)SSP_HEADER + elden_sensor_pack_table_bytes(out)||out->total>0x4000000u) return -1;','bounded64MiB readonly pack')
    patch('RpcPack.c','    const char *previous = 0;',
          '    const char *previous=0;uint32_t expected_name=0;uint64_t expected_data=data;','contiguous pack geometry ledger')
    patch('RpcPack.c','        if (name >= h->names || flags > SSP_DIRECTORY || names[name] != \'/\') return -1;',
          '''        if(name!=expected_name||name>=h->names||flags>SSP_DIRECTORY||names[name]!='/')return -1;
        uint32_t length=0;while(name+length<h->names&&names[name+length])length++;
        if(name+length>=h->names||!length||length>=SSP_PATH)return -1;
        char canonical[SSP_PATH];
        if(elden_sensor_pack_path((const char *)names+name,length,canonical,sizeof canonical)!=(int)length||
           compare(canonical,(const char *)names+name))return -1;
        expected_name=name+length+1;
        if(!(flags&SSP_DIRECTORY)){if(offset!=expected_data)return -1;expected_data+=size;}''','no aliased path/name/data extents')
    patch('RpcPack.c','    p->table = table;',
          '    if(expected_name!=h->names||expected_data!=h->total)return -1;\n    p->table = table;','no unused names/data suffix')
    patch('RpcPack.c','    const uint32_t bytes = elden_sensor_pack_table_bytes(h);',
          '    if(!p||!h||!h->count||h->count>SSP_MAX_ENTRIES||!h->names||h->names>SSP_MAX_NAMES||h->total>0x4000000u)return -1;\n    const uint32_t bytes = elden_sensor_pack_table_bytes(h);','header counts checked before table reads')
    patch('RpcPack.c','    if (!in || !length || in[0] != \'/\') return -1;',
          '''    if(!in||!length||!out||!capacity||length>SSP_PATH||in[0]!='/')return -1;
    if(in[length-1]==0)length--;
    for(uint32_t i=0;i<length;i++)if((uint8_t)in[i]<32||(uint8_t)in[i]>=127||in[i]=='\\\\')return -1;''','no path embedded NUL/control/backslash/truncation')
    patch('RpcCore.c','    SntText t;\n    const uint32_t changes = __atomic_load_n(&c->link_changes, __ATOMIC_ACQUIRE);',
          '    SntText t;\n    if(c->phase==PhaseStopped)return 0;\n    if(!c->ops->live(CTX))return stop(c,SsrStChannel,-125,"session stopped; memory retained");\n    const uint32_t changes = __atomic_load_n(&c->link_changes, __ATOMIC_ACQUIRE);','explicit stop/live admission before step')
    patch('RpcCore.c','            forget_session(c);\n            c->phase = PhaseChannel;\n            c->status.stage = SsrStChannel;',
          '            return stop(c,SsrStChannel,-116,"session changed; mapped heap retained to reset");','no heap/cookie reuse after link change')
    begin=out['RpcCore.c'].index('static void forget_session(');end=out['RpcCore.c'].index('\nstatic int attach(',begin)
    patch('RpcCore.c',out['RpcCore.c'][begin:end],'','remove now-forbidden heap/session reset helper')
    patch('RpcCore.c','        c->pack_done = 1;\n        c->status.stage = SsrStPack;',
          '        if(c->phase==PhaseStopped)return 0;\n        c->pack_done = 1;\n        c->status.stage = SsrStPack;','failed pack cannot override terminal state')
    # Each invoke caller already has the same source guard; count all six
    # sites explicitly. A link/stop cannot fall through into session reuse.
    anchor='    if (rc == InvokeLink) return 1;'
    if out['RpcCore.c'].count(anchor)!=6:raise ValueError('Original invoke/link call-site count changed')
    out['RpcCore.c']=out['RpcCore.c'].replace(anchor,'    if(rc==InvokeLink)return stop(c,SsrStChannel,c->status.error?c->status.error:-116,"invoke session closed; memory retained");')
    deltas.append({'file':'RpcCore.c','reason':'six actual invoke-link sites terminate and retain memory'})
    # PianoSensors / Linux fastrpc_get_args fix: every invoke (including 0-buffer
    # invokes like adsp_listener init2) carries the 4 KiB metadata payload page
    # (384 zero bytes for 16 fds + 64 crcs), eliminating 0x8000040e EBADPARM.
    patch('RpcCore.c',
          '    if (n) metadata(c, args, n);',
          '    metadata(c, args, n);',
          'always populate 4 KiB FastRPC metadata payload page even when n==0')
    patch('RpcCore.c',
          '    put64(message + 24, n ? bus(c, c->cfg.arena_pa + kMeta) : 0);\n    put64(message + 32, n ? kPage : 0);',
          '    put64(message + 24, bus(c, c->cfg.arena_pa + kMeta));\n    put64(message + 32, kPage);',
          'always attach 4 KiB metadata payload page address/size on FastRPC invoke')
    patch('RpcCore.c',
          '    if (rc || value) return stop(c, SsrStListen, rc ? rc : value, "adsp_listener init2 failed");',
          '''    begin(c, &t, "init2"); elden_sensor_text_kd(&t, "rc", rc); elden_sensor_text_kd(&t, "value", value); end(c);
    if (rc || value) return stop(c, SsrStListen, rc ? rc : value, "adsp_listener init2 failed");''',
          'log exact adsp_listener init2 return code after 4 KiB payload page fix')
    # Controlled pure-memory writable scratch layer strictly limited to
    # /mnt/vendor/persist/sensors/registry/ (never touches UFS persist).
    patch('RpcPrivate.h',
          '''typedef struct {
    int used;
    uint32_t entry;
    uint64_t position;
} SsrFile;
typedef struct {
    int used;
    uint32_t entry, cursor;
} SsrDir;''',
          '''enum {SSR_SCRATCH_FILES = 512, SSR_SCRATCH_ARENA = 0x100000u};
typedef struct {
    uint8_t state; /* 0=unused, 1=file, 2=deleted, 3=dir */
    uint32_t offset;
    uint32_t size;
    uint32_t cap;
    char path[SSP_PATH];
} SsrScratchEntry;
typedef struct {
    SsrScratchEntry files[SSR_SCRATCH_FILES];
    uint32_t arena_used;
    uint32_t writes;
    uint32_t write_bytes;
    uint8_t arena[SSR_SCRATCH_ARENA];
} SsrScratch;
typedef struct {
    int used;
    uint32_t entry;
    uint64_t position;
    int scratch;
    int writable;
    int append;
} SsrFile;
typedef struct {
    int used;
    uint32_t entry, cursor;
    uint32_t scratch_cursor;
    int from_scratch;
    char dir_path[SSP_PATH];
} SsrDir;''',
          'in-memory registry scratch table and file/dir descriptors')
    patch('RpcPrivate.h',
          '    SsrDir dir[SSR_DIRS];',
          '    SsrDir dir[SSR_DIRS];\n    SsrScratch *scratch;',
          'pointer to lazily allocated in-memory registry scratch store')
    patch('RpcCore.c',
          '    kBudget = 40, kOpenLines = 32, kMissingLines = 64, kSummaries = 6,',
          '    kBudget = 80, kOpenLines = 0, kMissingLines = 64, kSummaries = 8,',
          'silence per-open synchronous IOLog spam during FastRPC registry burst')
    patch('RpcCore.c',
          '    elden_sensor_text_kd(&t, "heap", c->status.heap_used);',
          '''    elden_sensor_text_kd(&t, "heap", c->status.heap_used);
    elden_sensor_text_kd(&t, "ms", (int64_t)(now(c) - c->started_ms));
    if (c->scratch) {
        elden_sensor_text_kd(&t, "writes", c->scratch->writes);
        elden_sensor_text_kd(&t, "wbytes", c->scratch->write_bytes);
    }''',
          'log in-memory scratch write counters in quiet summary')
    patch('RpcCore.c',
          '    c->result = call(c, handle, sc, length);\n    if (c->result) c->out_length = 0;\n    c->summary_due = 1;',
          '''    c->result = call(c, handle, sc, length);
    if (c->result) c->out_length = 0;
    if (c->status.calls && (c->status.calls % 200u) == 0u) {
        begin(c, &t, "progress");
        elden_sensor_text_kd(&t, "calls", c->status.calls);
        elden_sensor_text_kd(&t, "opens", c->status.opens);
        elden_sensor_text_kd(&t, "reads", c->status.reads);
        elden_sensor_text_kd(&t, "missing", c->status.missing);
        elden_sensor_text_kd(&t, "ms", (int64_t)(now(c) - c->started_ms));
        end(c);
    }
    c->summary_due = 1;''',
          'emit compact progress summary every 200 FastRPC calls instead of per-open logs')
    patch('RpcCore.c',
          '''        c->file[i].used = 1;
        c->file[i].entry = (uint32_t)index;
        c->file[i].position = 0;''',
          '''        c->file[i].used = 1;
        c->file[i].entry = (uint32_t)index;
        c->file[i].position = 0;
        c->file[i].scratch = -1;
        c->file[i].writable = 0;
        c->file[i].append = 0;''',
          'initialize pack-backed file descriptor scratch metadata')
    s_start = out['RpcCore.c'].index('static int32_t std_open(')
    s_end = out['RpcCore.c'].index('\n/* ---- the other local interfaces ---- */', s_start)
    patch('RpcCore.c', out['RpcCore.c'][s_start:s_end], '''static int scratch_allowed(const char *path)
{
    static const char prefix[] = "/mnt/vendor/persist/sensors/registry/";
    for (uint32_t i = 0; prefix[i]; ++i) if (path[i] != prefix[i]) return 0;
    return path[sizeof(prefix) - 1] != 0;
}

static int scratch_dir_allowed(const char *path)
{
    static const char root[] = "/mnt/vendor/persist/sensors/registry";
    return same(path, root) || scratch_allowed(path);
}

static int scratch_ensure(SsrCore *c)
{
    if (c->scratch) return 0;
    SsrScratch *s = (SsrScratch *)c->ops->alloc(CTX, (uint32_t)sizeof(SsrScratch));
    if (!s) return -1;
    clear((uint8_t *)s, (uint32_t)sizeof(SsrScratch));
    c->scratch = s;
    return 0;
}

static int scratch_find(const SsrCore *c, const char *path)
{
    if (!c->scratch) return -1;
    for (uint32_t i = 0; i < SSR_SCRATCH_FILES; ++i) {
        if (c->scratch->files[i].state && same(c->scratch->files[i].path, path)) return (int)i;
    }
    return -1;
}

static int scratch_slot(SsrCore *c, const char *path)
{
    int idx = scratch_find(c, path);
    if (idx >= 0) return idx;
    if (scratch_ensure(c)) return -1;
    for (uint32_t i = 0; i < SSR_SCRATCH_FILES; ++i) {
        if (!c->scratch->files[i].state) {
            uint32_t n = 0;
            while (path[n] && n + 1 < SSP_PATH) { c->scratch->files[i].path[n] = path[n]; n++; }
            c->scratch->files[i].path[n] = 0;
            c->scratch->files[i].offset = 0;
            c->scratch->files[i].size = 0;
            c->scratch->files[i].cap = 0;
            return (int)i;
        }
    }
    return -1;
}

static int32_t scratch_grow(SsrCore *c, SsrScratchEntry *se, uint32_t need)
{
    if (need <= se->cap) return SSR_OK;
    uint32_t new_cap = se->cap ? se->cap : 4096u;
    while (new_cap < need) {
        if (new_cap > SSR_SCRATCH_ARENA / 2u) { new_cap = need; break; }
        new_cap *= 2u;
    }
    new_cap = (new_cap + 15u) & ~15u;
    if (new_cap > SSR_SCRATCH_ARENA || new_cap > SSR_SCRATCH_ARENA - c->scratch->arena_used) return SSR_ENOMEMORY;
    const uint32_t new_off = c->scratch->arena_used;
    c->scratch->arena_used += new_cap;
    clear(c->scratch->arena + new_off, new_cap);
    if (se->size) copy(c->scratch->arena + new_off, c->scratch->arena + se->offset, se->size);
    se->offset = new_off;
    se->cap = new_cap;
    return SSR_OK;
}

/* n bytes of the pack at offset into the arena. */
static int32_t read_bytes(SsrCore *c, uint64_t offset, uint8_t *to, uint32_t n)
{
    for (uint32_t done = 0; done < n;) {
        if (!c->ops->live(CTX)) return SSR_EINTERRUPTED;
        const uint32_t chunk = n - done < SSR_BOUNCE ? n - done : SSR_BOUNCE;
        if (c->ops->pack_read(CTX, offset + done, c->cfg.bounce, chunk)) return SSR_EFAILED;
        copy(to + done, c->cfg.bounce, chunk);
        done += chunk;
    }
    return SSR_OK;
}

static int32_t open_scratch_fd(SsrCore *c, const char *path, int si, int writable, int append, uint32_t *fd)
{
    SntText t;
    SsrScratchEntry *se = &c->scratch->files[si];
    for (uint32_t i = 0; i < SSR_FILES; ++i) {
        if (c->file[i].used) continue;
        c->file[i].used = 1;
        c->file[i].entry = 0;
        c->file[i].scratch = si;
        c->file[i].writable = writable;
        c->file[i].append = append;
        c->file[i].position = append ? se->size : 0;
        *fd = i + 16;
        c->status.opens++;
        if (rationed(c, &c->open_lines, kOpenLines)) {
            begin(c, &t, writable ? "wopen " : "sopen ");
            elden_sensor_text_str(&t, path);
            elden_sensor_text_kd(&t, "bytes", (int64_t)se->size);
            end(c);
        }
        return SSR_OK;
    }
    return SSR_ENOMEMORY;
}

static int32_t std_open(SsrCore *c, const Buf *name, const Buf *mode, uint32_t *fd)
{
    char path[SSP_PATH];
    if (!text_arg(name) || !text_arg(mode)) return SSR_EBADPARM;
    if (elden_sensor_pack_path((const char *)name->p, name->n, path, sizeof path) < 0) return SSR_EFAILED;
    const int is_write = write_mode(mode);
    if (is_write) {
        if (!scratch_allowed(path)) return refuse(c, "write open", name);
        int is_trunc = 0, is_append = 0;
        for (uint32_t i = 0; i + 1 < mode->n; ++i) {
            if (mode->p[i] == 'w') is_trunc = 1;
            if (mode->p[i] == 'a') is_append = 1;
        }
        const int is_create = is_trunc || is_append;
        if (scratch_ensure(c)) return SSR_ENOMEMORY;
        int si = scratch_find(c, path);
        const int pi = elden_sensor_pack_find(&c->pack, path);
        if (si >= 0) {
            SsrScratchEntry *se = &c->scratch->files[si];
            if (se->state == 3) return SSR_EFAILED;
            if (se->state == 2) {
                if (!is_create) { missing(c, "missing", path); return SSR_EFAILED; }
                se->state = 1; se->size = 0; se->cap = 0; se->offset = 0;
            } else if (is_trunc) {
                se->size = 0;
            }
        } else {
            if (pi >= 0) {
                SspEntry e;
                elden_sensor_pack_entry(&c->pack, (uint32_t)pi, &e);
                if (e.flags & SSP_DIRECTORY) return SSR_EFAILED;
                si = scratch_slot(c, path);
                if (si < 0) return SSR_ENOMEMORY;
                SsrScratchEntry *se = &c->scratch->files[si];
                se->state = 1; se->size = 0; se->cap = 0; se->offset = 0;
                if (!is_trunc && e.size > 0) {
                    if (e.size > SSR_SCRATCH_ARENA) return SSR_ENOMEMORY;
                    int32_t rc = scratch_grow(c, se, (uint32_t)e.size);
                    if (rc) return rc;
                    rc = read_bytes(c, e.offset, c->scratch->arena + se->offset, (uint32_t)e.size);
                    if (rc) return rc;
                    se->size = (uint32_t)e.size;
                }
            } else {
                if (!is_create) { missing(c, "missing", path); return SSR_EFAILED; }
                si = scratch_slot(c, path);
                if (si < 0) return SSR_ENOMEMORY;
                SsrScratchEntry *se = &c->scratch->files[si];
                se->state = 1; se->size = 0; se->cap = 0; se->offset = 0;
            }
        }
        return open_scratch_fd(c, path, si, 1, is_append, fd);
    }
    const int si = scratch_find(c, path);
    if (si >= 0) {
        const uint8_t st = c->scratch->files[si].state;
        if (st == 2 || st == 3) { missing(c, "missing", path); return SSR_EFAILED; }
        return open_scratch_fd(c, path, si, 0, 0, fd);
    }
    const int index = elden_sensor_pack_find(&c->pack, path);
    if (index < 0) {
        missing(c, "missing", path);
        return SSR_EFAILED;
    }
    return open_entry(c, path, index, fd);
}

static int32_t std_open_env(SsrCore *c, const Buf *env, const Buf *name, const Buf *mode, uint32_t *fd)
{
    char joined[SSP_PATH], path[SSP_PATH];
    if (!text_arg(env) || !text_arg(name) || !text_arg(mode)) return SSR_EBADPARM;
    if (name->p[0] == '/') return std_open(c, name, mode, fd);
    if (write_mode(mode)) return refuse(c, "write open", name);
    const char *list = same((const char *)env->p, "ADSP_AVS_CFG_PATH") ? "/vendor/etc/acdbdata" : c->library_path;
    for (uint32_t at = 0;;) {
        uint32_t n = 0;
        while (list[at] && list[at] != ';' && n + 1 < sizeof joined) joined[n++] = list[at++];
        if (n + 1 + name->n <= sizeof joined) {
            joined[n++] = '/';
            copy((uint8_t *)joined + n, name->p, name->n);
            if (elden_sensor_pack_path(joined, n + name->n, path, sizeof path) >= 0) {
                const int index = elden_sensor_pack_find(&c->pack, path);
                if (index >= 0) return open_entry(c, path, index, fd);
            }
        }
        while (list[at] && list[at] != ';') at++;
        if (!list[at]) break;
        at++;
    }
    SntText t;
    elden_sensor_text_start(&t, joined, sizeof joined);
    elden_sensor_text_char(&t, '$');
    text_of(&t, env->p, env->n);
    elden_sensor_text_char(&t, '/');
    text_of(&t, name->p, name->n);
    missing(c, "missing", joined);
    return SSR_EFAILED;
}

static int32_t std_read(SsrCore *c, const Call *k)
{
    if (k->in_count < 1 || k->in[0].n < 8 || k->out_count < 2 || k->out[0].n < 8) return SSR_EBADPARM;
    SsrFile *f = file_of(c, get32(k->in[0].p));
    const uint32_t asked = get32(k->in[0].p + 4);
    if (!f || asked > k->out[1].n) return SSR_EBADPARM;
    if (f->scratch >= 0) {
        if (!c->scratch || c->scratch->files[f->scratch].state != 1) return SSR_EFAILED;
        const SsrScratchEntry *se = &c->scratch->files[f->scratch];
        const uint64_t left = f->position < se->size ? se->size - f->position : 0;
        const uint32_t n = left < asked ? (uint32_t)left : asked;
        if (n) copy(k->out[1].p, c->scratch->arena + se->offset + (uint32_t)f->position, n);
        f->position += n;
        c->status.reads++;
        c->status.bytes += n;
        put32(k->out[0].p, n);
        put32(k->out[0].p + 4, n < asked);
        return SSR_OK;
    }
    SspEntry e;
    elden_sensor_pack_entry(&c->pack, f->entry, &e);
    const uint64_t left = f->position < e.size ? e.size - f->position : 0;
    const uint32_t n = left < asked ? (uint32_t)left : asked;
    const int32_t rc = read_bytes(c, e.offset + f->position, k->out[1].p, n);
    if (rc) return rc;
    f->position += n;
    c->status.reads++;
    c->status.bytes += n;
    put32(k->out[0].p, n);
    put32(k->out[0].p + 4, n < asked);
    return SSR_OK;
}

static int32_t std_write(SsrCore *c, const Call *k)
{
    if (k->in_count < 2 || k->in[0].n < 8 || k->out_count < 1 || k->out[0].n < 8) return SSR_EBADPARM;
    SsrFile *f = file_of(c, get32(k->in[0].p));
    const uint32_t n = get32(k->in[0].p + 4);
    if (!f || f->scratch < 0 || !f->writable || !c->scratch || n > k->in[1].n) return SSR_EBADPARM;
    SsrScratchEntry *se = &c->scratch->files[f->scratch];
    if (se->state != 1) return SSR_EFAILED;
    if (f->append) f->position = se->size;
    if (f->position > SSR_SCRATCH_ARENA || n > SSR_SCRATCH_ARENA - f->position) return SSR_ENOMEMORY;
    const uint32_t end_pos = (uint32_t)(f->position + n);
    if (end_pos > se->cap) {
        const int32_t rc = scratch_grow(c, se, end_pos);
        if (rc) return rc;
    }
    if (f->position > se->size) clear(c->scratch->arena + se->offset + se->size, (uint32_t)(f->position - se->size));
    if (n) copy(c->scratch->arena + se->offset + (uint32_t)f->position, k->in[1].p, n);
    f->position += n;
    if (f->position > se->size) se->size = (uint32_t)f->position;
    c->scratch->writes++;
    c->scratch->write_bytes += n;
    put32(k->out[0].p, n);
    put32(k->out[0].p + 4, 0);
    return SSR_OK;
}

static int32_t std_gets(SsrCore *c, const Call *k)
{
    if (k->in_count < 1 || k->in[0].n < 8 || k->out_count < 2 || k->out[0].n < 4) return SSR_EBADPARM;
    SsrFile *f = file_of(c, get32(k->in[0].p));
    uint32_t asked = get32(k->in[0].p + 4);
    if (!f || asked > k->out[1].n) return SSR_EBADPARM;
    if (f->scratch >= 0) {
        if (!c->scratch || c->scratch->files[f->scratch].state != 1) return SSR_EFAILED;
        const SsrScratchEntry *se = &c->scratch->files[f->scratch];
        if (!asked || f->position >= se->size) { put32(k->out[0].p, 1); return SSR_OK; }
        if (asked > SSR_BOUNCE) asked = SSR_BOUNCE;
        const uint64_t left = se->size - f->position;
        uint32_t n = left < asked - 1 ? (uint32_t)left : asked - 1;
        const uint8_t *src = c->scratch->arena + se->offset + (uint32_t)f->position;
        for (uint32_t i = 0; i < n; ++i) if (src[i] == '\\n') { n = i + 1; break; }
        if (n) copy(k->out[1].p, src, n);
        k->out[1].p[n] = 0;
        f->position += n;
        put32(k->out[0].p, 0);
        return SSR_OK;
    }
    SspEntry e;
    elden_sensor_pack_entry(&c->pack, f->entry, &e);
    if (!asked || f->position >= e.size) {
        put32(k->out[0].p, 1);
        return SSR_OK;
    }
    if (asked > SSR_BOUNCE) asked = SSR_BOUNCE;
    const uint64_t left = e.size - f->position;
    uint32_t n = left < asked - 1 ? (uint32_t)left : asked - 1;
    if (n && c->ops->pack_read(CTX, e.offset + f->position, c->cfg.bounce, n)) return SSR_EFAILED;
    for (uint32_t i = 0; i < n; ++i) if (c->cfg.bounce[i] == '\\n') {n = i + 1; break;}
    copy(k->out[1].p, c->cfg.bounce, n);
    k->out[1].p[n] = 0;
    f->position += n;
    put32(k->out[0].p, 0);
    return SSR_OK;
}

static uint64_t file_size_of(const SsrCore *c, const SsrFile *f)
{
    if (f->scratch >= 0) return (c->scratch && c->scratch->files[f->scratch].state == 1) ? c->scratch->files[f->scratch].size : 0;
    SspEntry e;
    elden_sensor_pack_entry(&c->pack, f->entry, &e);
    return e.size;
}

static int32_t std_seek(SsrCore *c, const Call *k)
{
    if (k->in_count < 1 || k->in[0].n < 12) return SSR_EBADPARM;
    SsrFile *f = file_of(c, get32(k->in[0].p));
    if (!f) return SSR_EBADPARM;
    const uint64_t fsz = file_size_of(c, f);
    const int64_t offset = (int32_t)get32(k->in[0].p + 4);
    const uint32_t whence = get32(k->in[0].p + 8);
    const int64_t base = whence == 0 ? 0 : whence == 1 ? (int64_t)f->position : whence == 2 ? (int64_t)fsz : -1;
    if (base < 0 || (offset > 0 && base > INT64_MAX - offset) || base + offset < 0) return SSR_EFAILED;
    f->position = (uint64_t)(base + offset);
    return SSR_OK;
}

static int32_t std_position(SsrCore *c, const Call *k)
{
    if (k->in_count < 1 || k->in[0].n < 4) return SSR_EBADPARM;
    SsrFile *f = file_of(c, get32(k->in[0].p));
    if (!f) return SSR_EBADPARM;
    const uint64_t fsz = file_size_of(c, f);
    switch (k->method) {
    case 8:                                       /* ftell */
        if (k->out_count < 1 || k->out[0].n < 4) return SSR_EBADPARM;
        put32(k->out[0].p, (uint32_t)f->position);
        return SSR_OK;
    case 10:                                      /* flen */
        if (k->out_count < 1 || k->out[0].n < 8) return SSR_EBADPARM;
        put64(k->out[0].p, fsz);
        return SSR_OK;
    case 11:                                      /* rewind */
        f->position = 0;
        return SSR_OK;
    case 12:                                      /* feof */
        if (k->out_count < 1 || k->out[0].n < 4) return SSR_EBADPARM;
        put32(k->out[0].p, f->position >= fsz);
        return SSR_OK;
    default:                                      /* ferror (13): there are none */
        if (k->out_count < 1 || k->out[0].n < 4) return SSR_EBADPARM;
        put32(k->out[0].p, 0);
        return SSR_OK;
    }
}

static int32_t std_close(SsrCore *c, const Call *k)
{
    if (k->in_count < 1 || k->in[0].n < 4) return SSR_EBADPARM;
    SsrFile *f = file_of(c, get32(k->in[0].p));
    if (!f) return SSR_EBADPARM;
    f->used = 0;
    f->scratch = -1;
    f->writable = 0;
    f->append = 0;
    return SSR_OK;
}

static int32_t std_getenv(SsrCore *c, const Call *k)
{
    if (k->in_count < 2 || !text_arg(&k->in[1]) || k->out_count < 2 || k->out[0].n < 4) return SSR_EBADPARM;
    const char *name = (const char *)k->in[1].p;
    const char *value = same(name, "ADSP_LIBRARY_PATH") || same(name, "DSP_LIBRARY_PATH") ? c->library_path :
                        same(name, "ADSP_AVS_CFG_PATH") ? "/vendor/etc/acdbdata" : 0;
    if (!value) return -1;
    uint32_t n = 0;
    while (value[n]) n++;
    put32(k->out[0].p, n + 1);
    if (k->out[1].n) {
        const uint32_t room = n + 1 < k->out[1].n ? n + 1 : k->out[1].n;
        copy(k->out[1].p, (const uint8_t *)value, room - 1);
        k->out[1].p[room - 1] = 0;
    }
    return SSR_OK;
}

static int32_t std_opendir(SsrCore *c, const Call *k)
{
    char path[SSP_PATH];
    SspEntry e;
    if (k->in_count < 2 || !text_arg(&k->in[1]) || k->out_count < 1 || k->out[0].n < 8) return SSR_EBADPARM;
    if (elden_sensor_pack_path((const char *)k->in[1].p, k->in[1].n, path, sizeof path) < 0) return SSR_EFAILED;
    const int index = elden_sensor_pack_find(&c->pack, path);
    int from_scratch = 0;
    if (index >= 0) {
        elden_sensor_pack_entry(&c->pack, (uint32_t)index, &e);
        if (!(e.flags & SSP_DIRECTORY)) return SSR_EFAILED;
    } else {
        const int si = scratch_find(c, path);
        if (si < 0 || c->scratch->files[si].state != 3) {
            missing(c, "missing dir", path);
            return SSR_EFAILED;
        }
        from_scratch = 1;
    }
    for (uint32_t i = 0; i < SSR_DIRS; ++i) {
        if (c->dir[i].used) continue;
        c->dir[i].used = 1;
        c->dir[i].entry = from_scratch ? 0 : (uint32_t)index;
        c->dir[i].cursor = 0;
        c->dir[i].scratch_cursor = 0;
        c->dir[i].from_scratch = from_scratch;
        uint32_t pn = 0;
        while (path[pn] && pn + 1 < SSP_PATH) { c->dir[i].dir_path[pn] = path[pn]; pn++; }
        c->dir[i].dir_path[pn] = 0;
        put64(k->out[0].p, i + 1);
        return SSR_OK;
    }
    return SSR_ENOMEMORY;
}

static SsrDir *dir_of(SsrCore *c, const Call *k)
{
    if (k->in_count < 1 || k->in[0].n < 8) return 0;
    const uint64_t handle = get64(k->in[0].p);
    if (!handle || handle > SSR_DIRS || !c->dir[handle - 1].used) return 0;
    return &c->dir[handle - 1];
}

static const char *direct_child_leaf(const char *dir_path, const char *full)
{
    uint32_t i = 0;
    if (dir_path[0] == '/' && dir_path[1] == 0) {
        if (full[0] != '/' || !full[1]) return 0;
        i = 1;
    } else {
        while (dir_path[i]) { if (full[i] != dir_path[i]) return 0; i++; }
        if (full[i] != '/' || !full[i + 1]) return 0;
        i++;
    }
    for (uint32_t j = i; full[j]; ++j) if (full[j] == '/') return 0;
    return full + i;
}

static int32_t std_readdir(SsrCore *c, const Call *k)
{
    SsrDir *d = dir_of(c, k);
    SspEntry e;
    const char *leaf = 0;
    if (!d || k->out_count < 1 || k->out[0].n < 264) return SSR_EBADPARM;
    if (!d->from_scratch) {
        while (elden_sensor_pack_child(&c->pack, d->entry, &d->cursor, &e, &leaf) == 1) {
            if (c->scratch) {
                char full[SSP_PATH];
                uint32_t p = 0;
                while (d->dir_path[p] && p + 1 < SSP_PATH) { full[p] = d->dir_path[p]; p++; }
                if (!(p == 1 && full[0] == '/') && p + 1 < SSP_PATH) full[p++] = '/';
                for (uint32_t j = 0; leaf[j] && p + 1 < SSP_PATH; ++j) full[p++] = leaf[j];
                full[p] = 0;
                const int si = scratch_find(c, full);
                if (si >= 0 && c->scratch->files[si].state == 2) continue;
            }
            uint32_t n = 0;
            for (; leaf[n] && n < 255; ++n) k->out[0].p[4 + n] = (uint8_t)leaf[n];
            return SSR_OK;
        }
    }
    if (c->scratch) {
        while (d->scratch_cursor < SSR_SCRATCH_FILES) {
            const SsrScratchEntry *se = &c->scratch->files[d->scratch_cursor++];
            if (se->state != 1 && se->state != 3) continue;
            leaf = direct_child_leaf(d->dir_path, se->path);
            if (!leaf) continue;
            if (!d->from_scratch && elden_sensor_pack_find(&c->pack, se->path) >= 0) continue;
            uint32_t n = 0;
            for (; leaf[n] && n < 255; ++n) k->out[0].p[4 + n] = (uint8_t)leaf[n];
            return SSR_OK;
        }
    }
    put32(k->out[0].p + 260, 1);
    return SSR_OK;
}

static int32_t std_closedir(SsrCore *c, const Call *k)
{
    SsrDir *d = dir_of(c, k);
    if (!d) return SSR_EBADPARM;
    d->used = 0;
    return SSR_OK;
}

static int32_t std_stat(SsrCore *c, const Call *k)
{
    char path[SSP_PATH];
    SspEntry e;
    if (k->in_count < 2 || !text_arg(&k->in[1]) || k->out_count < 1 || k->out[0].n < 96) return SSR_EBADPARM;
    if (elden_sensor_pack_path((const char *)k->in[1].p, k->in[1].n, path, sizeof path) < 0) return SSR_EFAILED;
    const int si = scratch_find(c, path);
    if (si >= 0) {
        const SsrScratchEntry *se = &c->scratch->files[si];
        if (se->state == 2) { missing(c, "missing stat", path); return SSR_EFAILED; }
        put32(k->out[0].p + 24, se->state == 3 ? 040755 : 0100644);
        put32(k->out[0].p + 28, 1);
        put64(k->out[0].p + 40, se->state == 3 ? 0 : se->size);
        return SSR_OK;
    }
    const int index = elden_sensor_pack_find(&c->pack, path);
    if (index < 0) {
        missing(c, "missing stat", path);
        return SSR_EFAILED;
    }
    elden_sensor_pack_entry(&c->pack, (uint32_t)index, &e);
    const int rw = scratch_dir_allowed(path);
    put32(k->out[0].p + 24, e.flags & SSP_DIRECTORY ? (rw ? 040755 : 040555) : (rw ? 0100644 : 0100444));
    put32(k->out[0].p + 28, 1);
    put64(k->out[0].p + 40, e.size);
    return SSR_OK;
}

static int32_t std_exists(SsrCore *c, const Call *k)
{
    char path[SSP_PATH];
    if (k->in_count < 2 || !text_arg(&k->in[1]) || k->out_count < 1 || k->out[0].n < 1) return SSR_EBADPARM;
    if (elden_sensor_pack_path((const char *)k->in[1].p, k->in[1].n, path, sizeof path) < 0) return SSR_EFAILED;
    const int si = scratch_find(c, path);
    if (si >= 0) {
        k->out[0].p[0] = (c->scratch->files[si].state == 1 || c->scratch->files[si].state == 3) ? 1 : 0;
        return SSR_OK;
    }
    const int index = elden_sensor_pack_find(&c->pack, path);
    k->out[0].p[0] = index >= 0;
    if (index < 0 && c->cfg.log >= 2) missing(c, "exists no", path);
    return SSR_OK;
}

static int32_t std_mkdir(SsrCore *c, const Call *k)
{
    char path[SSP_PATH];
    SspEntry e;
    if (k->in_count < 2 || !text_arg(&k->in[1])) return SSR_EBADPARM;
    if (elden_sensor_pack_path((const char *)k->in[1].p, k->in[1].n, path, sizeof path) < 0) return SSR_EFAILED;
    const int si = scratch_find(c, path);
    if (si >= 0 && c->scratch->files[si].state == 3) return SSR_OK;
    const int index = elden_sensor_pack_find(&c->pack, path);
    if (index >= 0) {
        elden_sensor_pack_entry(&c->pack, (uint32_t)index, &e);
        if (e.flags & SSP_DIRECTORY) return SSR_OK;
    }
    if (scratch_dir_allowed(path)) {
        const int slot = scratch_slot(c, path);
        if (slot < 0) return SSR_ENOMEMORY;
        c->scratch->files[slot].state = 3;
        return SSR_OK;
    }
    return refuse(c, "mkdir", &k->in[1]);
}

static int32_t std_fremove(SsrCore *c, const Call *k)
{
    char path[SSP_PATH];
    if (k->in_count < 2 || !text_arg(&k->in[1])) return SSR_EBADPARM;
    if (elden_sensor_pack_path((const char *)k->in[1].p, k->in[1].n, path, sizeof path) < 0) return SSR_EFAILED;
    if (!scratch_allowed(path)) return refuse(c, "fremove", &k->in[1]);
    const int si = scratch_find(c, path);
    const int pi = elden_sensor_pack_find(&c->pack, path);
    if (si < 0 && pi < 0) return SSR_EFAILED;
    if (si >= 0 && c->scratch->files[si].state == 2) return SSR_EFAILED;
    const int slot = scratch_slot(c, path);
    if (slot < 0) return SSR_ENOMEMORY;
    c->scratch->files[slot].state = 2;
    c->scratch->files[slot].size = 0;
    return SSR_OK;
}

static int32_t std_ftrunc(SsrCore *c, const Call *k)
{
    if (k->in_count < 1 || k->in[0].n < 12) return SSR_EBADPARM;
    SsrFile *f = file_of(c, get32(k->in[0].p + 4));
    const uint32_t new_len = get32(k->in[0].p + 8);
    if (!f || f->scratch < 0 || !f->writable || !c->scratch) return SSR_EBADPARM;
    SsrScratchEntry *se = &c->scratch->files[f->scratch];
    if (se->state != 1) return SSR_EFAILED;
    if (new_len > se->cap) {
        const int32_t rc = scratch_grow(c, se, new_len);
        if (rc) return rc;
    }
    if (new_len > se->size) clear(c->scratch->arena + se->offset + se->size, new_len - se->size);
    se->size = new_len;
    return SSR_OK;
}

static int32_t std_frename(SsrCore *c, const Call *k)
{
    char old_path[SSP_PATH], new_path[SSP_PATH];
    if (k->in_count < 3 || !text_arg(&k->in[1]) || !text_arg(&k->in[2])) return SSR_EBADPARM;
    if (elden_sensor_pack_path((const char *)k->in[1].p, k->in[1].n, old_path, sizeof old_path) < 0) return SSR_EFAILED;
    if (elden_sensor_pack_path((const char *)k->in[2].p, k->in[2].n, new_path, sizeof new_path) < 0) return SSR_EFAILED;
    if (!scratch_allowed(old_path) || !scratch_allowed(new_path)) return refuse(c, "frename", &k->in[1]);
    if (same(old_path, new_path)) return SSR_OK;
    if (scratch_ensure(c)) return SSR_ENOMEMORY;
    const int osi = scratch_find(c, old_path);
    const int opi = elden_sensor_pack_find(&c->pack, old_path);
    if (osi >= 0 && c->scratch->files[osi].state == 2) return SSR_EFAILED;
    if (osi < 0 && opi < 0) return SSR_EFAILED;
    const int nsi = scratch_slot(c, new_path);
    if (nsi < 0) return SSR_ENOMEMORY;
    SsrScratchEntry *dst = &c->scratch->files[nsi];
    dst->state = 1; dst->size = 0; dst->cap = 0; dst->offset = 0;
    if (osi >= 0) {
        SsrScratchEntry *src = &c->scratch->files[osi];
        if (src->state != 1) return SSR_EFAILED;
        if (src->size) {
            const int32_t rc = scratch_grow(c, dst, src->size);
            if (rc) return rc;
            copy(c->scratch->arena + dst->offset, c->scratch->arena + src->offset, src->size);
            dst->size = src->size;
        }
        src->state = 2; src->size = 0;
    } else {
        SspEntry e;
        elden_sensor_pack_entry(&c->pack, (uint32_t)opi, &e);
        if (e.flags & SSP_DIRECTORY) return SSR_EFAILED;
        if (e.size > SSR_SCRATCH_ARENA) return SSR_ENOMEMORY;
        if (e.size) {
            int32_t rc = scratch_grow(c, dst, (uint32_t)e.size);
            if (rc) return rc;
            rc = read_bytes(c, e.offset, c->scratch->arena + dst->offset, (uint32_t)e.size);
            if (rc) return rc;
            dst->size = (uint32_t)e.size;
        }
        const int tslot = scratch_slot(c, old_path);
        if (tslot >= 0) { c->scratch->files[tslot].state = 2; c->scratch->files[tslot].size = 0; }
    }
    return SSR_OK;
}

static int32_t std_print(SsrCore *c, const Call *k)
{
    SntText t;
    if (k->in_count < 2 || !k->in[1].n) return SSR_EBADPARM;
    if (ordinary(c)) {
        elden_sensor_text_start(&t, c->line, sizeof c->line);
        elden_sensor_text_str(&t, "[sensors] dsp: ");
        text_of(&t, k->in[1].p, k->in[1].n < 180 ? k->in[1].n : 180);
        end(c);
    }
    return SSR_OK;
}

static int32_t apps_std(SsrCore *c, const Call *k)
{
    SntText t;
    uint32_t fd = 0;
    int32_t rc;
    switch (k->method) {
    case 0:                                       /* fopen(name, mode) */
        if (k->in_count < 3 || k->out_count < 1 || k->out[0].n < 4) return SSR_EBADPARM;
        rc = std_open(c, &k->in[1], &k->in[2], &fd);
        if (!rc) put32(k->out[0].p, fd);
        return rc;
    case 2: case 14: case 23: return SSR_OK;      /* fflush, clearerr, fsync */
    case 17: case 18: return SSR_EUNSUPPORTED;    /* no fake environment writes */
    case 3: return std_close(c, k);
    case 4: return std_read(c, k);
    case 5: return std_write(c, k);
    case 8: case 10: case 11: case 12: case 13: return std_position(c, k);
    case 9: return std_seek(c, k);
    case 15: return std_print(c, k);
    case 16: return std_getenv(c, k);
    case 19:                                      /* fopen_with_env(env, delimiter, name, mode) */
        if (k->in_count < 5 || k->out_count < 1 || k->out[0].n < 4) return SSR_EBADPARM;
        rc = std_open_env(c, &k->in[1], &k->in[3], &k->in[4], &fd);
        if (!rc) put32(k->out[0].p, fd);
        return rc;
    case 20: return std_gets(c, k);
    case 22: return std_exists(c, k);
    case 24: return std_fremove(c, k);
    case 26: return std_opendir(c, k);
    case 27: return std_closedir(c, k);
    case 28: return std_readdir(c, k);
    case 29: return std_mkdir(c, k);
    case 30: return refuse(c, "rmdir", k->in_count > 1 ? &k->in[1] : 0);
    case 31: return std_stat(c, k);
    case 32: return std_ftrunc(c, k);
    case 33: return std_frename(c, k);
    default:
        c->status.unknown++;
        if (ordinary(c)) {
            begin(c, &t, "apps_std method");
            elden_sensor_text_kd(&t, "id", k->method);
            elden_sensor_text_str(&t, " unsupported");
            end(c);
        }
        return SSR_EUNSUPPORTED;
    }
}
''', 'controlled pure-memory writable scratch layer for /mnt/vendor/persist/sensors/registry/')
    # Portable public wrapper appends lifecycle/read-only facts, not a native
    # GLINK channel or SMMU mapper. Full donor body remains source bound.
    # Test original independent pack/table primitives with prefixed fixed code.
    test=data['PaganiTest-rpc.c'];start=test.index('/* ---- the pack built here ---- */');end=test.index('static uint8_t pack_store',start)
    pack_helpers=test[start:end]
    begin=test.index('static void paths(void)');end=test.index('/* A pack from scripts/',begin)
    tests=test[begin:end]
    for variable in ('pack_helpers','tests'):
        t=pack_helpers if variable=='pack_helpers' else tests
        t=re.sub(r'\bssp_','elden_sensor_pack_',t)
        if variable=='pack_helpers':pack_helpers=t
        else:tests=t
    out['RpcOriginalPackTests.inc']=pack_helpers+'\n'+tests
    out['RpcTestCheck.h']=data['PaganiTest-check.h']
    return out,deltas
