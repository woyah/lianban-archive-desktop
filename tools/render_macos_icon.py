"""Render the shared channel's existing three-bar identity as a native Mac icon."""
from pathlib import Path
import subprocess
import tempfile
from PIL import Image, ImageDraw

ROOT=Path(__file__).resolve().parents[1]
ASSETS=ROOT/'macos_app/Assets'

def render():
    ASSETS.mkdir(parents=True,exist_ok=True)
    red='#E5483B';paper='#FFFFFF';fold='#FFC8C0'
    svg=f'''<svg xmlns="http://www.w3.org/2000/svg" width="1024" height="1024" viewBox="0 0 1024 1024">
<rect x="64" y="64" width="896" height="896" rx="196" fill="{red}"/>
<rect x="236" y="210" width="556" height="614" rx="52" fill="{paper}"/>
<path d="M654 210H792V352Z" fill="{red}"/>
<path d="M654 210V352H792Z" fill="{fold}"/>
<rect x="322" y="560" width="90" height="170" rx="18" fill="{red}"/>
<rect x="470" y="452" width="90" height="278" rx="18" fill="{red}"/>
<rect x="618" y="370" width="90" height="360" rx="18" fill="{red}"/>
</svg>\n'''
    (ASSETS/'AppIcon.svg').write_text(svg)
    scale=4
    image=Image.new('RGBA',(1024*scale,1024*scale),(0,0,0,0));draw=ImageDraw.Draw(image)
    box=lambda values:tuple(int(value*scale) for value in values)
    draw.rounded_rectangle(box((64,64,960,960)),radius=196*scale,fill=red)
    draw.rounded_rectangle(box((236,210,792,824)),radius=52*scale,fill=paper)
    draw.polygon([(654*scale,210*scale),(792*scale,210*scale),(792*scale,352*scale)],fill=red)
    draw.polygon([(654*scale,210*scale),(654*scale,352*scale),(792*scale,352*scale)],fill=fold)
    for x,y,height in [(322,560,170),(470,452,278),(618,370,360)]:
        draw.rounded_rectangle(box((x,y,x+90,y+height)),radius=18*scale,fill=red)
    image=image.resize((1024,1024),Image.Resampling.LANCZOS)
    image.save(ASSETS/'AppIcon.png')
    image.resize((256,256),Image.Resampling.LANCZOS).save(ASSETS/'AppIcon-preview.png')
    work=Path(tempfile.mkdtemp(prefix='mac-icon-',dir=ROOT/'.build'))/'AppIcon.iconset';work.mkdir()
    for size in (16,32,128,256,512):
        for density in (1,2):
            suffix='@2x' if density==2 else ''
            image.resize((size*density,size*density),Image.Resampling.LANCZOS).save(work/f'icon_{size}x{size}{suffix}.png')
    subprocess.run(['/usr/bin/iconutil','-c','icns',str(work),'-o',str(ASSETS/'AppIcon.icns')],check=True)
    assert (ASSETS/'AppIcon.icns').read_bytes()[:4]==b'icns'
    assert Image.open(ASSETS/'AppIcon.png').size==(1024,1024)
    print('Created SVG, PNG, preview and native ICNS assets:',ASSETS)

if __name__=='__main__': render()
