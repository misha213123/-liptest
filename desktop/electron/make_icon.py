"""Generate the desktop icon without external dependencies."""
from pathlib import Path
import zlib,struct
size=256
def pixel(x,y):
    # dark tile with orange clapperboard
    c=(37,27,25,255)
    if min(x,y,255-x,255-y)<12:c=(77,48,35,255)
    if 40<=x<=216 and 101<=y<=209:c=(220,103,42,255)
    if 51<=x<=205 and 112<=y<=198:c=(45,30,26,255)
    if 36<=x<=215 and 55<=y<=94:
        c=(255,160,79,255) if ((x+y)//34)%2==0 else (66,37,27,255)
    if 113<=x<=158 and abs(y-155)<(x-113)*.62+1:c=(255,192,132,255)
    return bytes(c)
def chunk(name,data):return struct.pack('>I',len(data))+name+data+struct.pack('>I',zlib.crc32(name+data)&0xffffffff)
raw=b''.join(b'\0'+b''.join(pixel(x,y) for x in range(size)) for y in range(size))
Path(__file__).with_name('icon.png').write_bytes(b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',size,size,8,6,0,0,0))+chunk(b'IDAT',zlib.compress(raw,9))+chunk(b'IEND',b''))
