"""Add a short boot-argument alias to the otherwise unchanged qualified driver."""
from pathlib import Path
import hashlib
ROOT=Path(__file__).resolve().parent
SOURCE_SHA='98bbeba007cd84bbd89fec00e910fecd326b74f8a3600002bc8aa1401ead159c'

def source():
    data=(ROOT/'BacklightRuntime.cpp').read_bytes()
    if hashlib.sha256(data).hexdigest()!=SOURCE_SHA:raise ValueError('Backlight baseline changed')
    old='unsigned mode=0;PE_parse_boot_argn("elden-backlight",&mode,sizeof(mode));'
    new='unsigned mode=0;if(!PE_parse_boot_argn("elden-backlight",&mode,sizeof(mode)))PE_parse_boot_argn("ebl",&mode,sizeof(mode));'
    text=data.decode('utf-8')
    if text.count(old)!=1:raise ValueError('Ambiguous backlight entry')
    return text.replace(old,new).encode('utf-8')
