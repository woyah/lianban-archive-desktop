"""Build the native AppKit/WebKit Mac app, then package its verified app as a DMG."""
from pathlib import Path
import argparse
import hashlib
import json
import plistlib
import shutil
import subprocess
import sys
import tarfile
import tempfile

ROOT=Path(__file__).resolve().parents[1]
STATE=ROOT/'.runtime/native-app-build.json'
SOURCES=['macos_app/NativeCore.swift','macos_app/WindowHost.swift','macos_app/main.swift','macos_app/bootstrap.sh.in','macos_app/Assets/AppIcon.svg','macos_app/Assets/AppIcon.png','macos_app/Assets/AppIcon.icns','tools/build_macos_app.py']
def sha(path): return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def run(args): return subprocess.run([str(arg) for arg in args],check=True,cwd=ROOT)
def provenance(): return {name:sha(ROOT/name) for name in SOURCES}

def make_app(arch, binary=None):
    run([sys.executable,ROOT/'tools/build_manifest.py'])
    import setup_shared
    setup_shared.verify()
    version=json.loads((ROOT/'VERSION.json').read_text())['version']
    cache=ROOT/'.build/macos';cache.mkdir(parents=True,exist_ok=True)
    core=cache/f'lianban-archive-desktop-v{version}-macos-{arch}.tar.gz'
    if core.exists():
        with tarfile.open(core) as package:
            bundled=json.load(package.extractfile('lianban-archive-desktop/BUNDLE.json'))
            expected=json.loads((ROOT/'BUNDLE.json').read_text())
            assert bundled['sha256']['SOURCE_BASELINE.json']==sha(ROOT/'SOURCE_BASELINE.json')
            for name,digest in expected['sha256'].items():
                if name.startswith('vendor/python-') or name.endswith('win_amd64.whl'): continue
                assert bundled['sha256'][name]==digest,name
    else:
        from build_macos import build
        core=build(arch,cache)
    with tarfile.open(core) as package: bundle=json.load(package.extractfile('lianban-archive-desktop/BUNDLE.json'))
    work=Path(tempfile.mkdtemp(prefix='native-app-'+version+'-',dir=ROOT/'.build'))
    image=work/'image';app=image/'连板档案.app';macos=app/'Contents/MacOS';resources=app/'Contents/Resources'
    macos.mkdir(parents=True);resources.mkdir()
    payload=resources/core.name;shutil.copy2(core,payload)
    (resources/'payload.sha256').write_text(sha(payload)+'  '+payload.name+'\n')
    (resources/'VERSION.json').write_text(json.dumps({'version':version},indent=2)+'\n')
    shutil.copy2(ROOT/'macos_app/Assets/AppIcon.icns',resources/'AppIcon.icns')
    bootstrap=(ROOT/'macos_app/bootstrap.sh.in').read_text().replace('@VERSION@',version).replace('@BUNDLE_ID@',bundle['id']).replace('@ARCHIVE@',core.name)
    bootstrap=bootstrap.replace('if [ "$arch" != arm64 ]','if [ "$arch" != '+arch+' ]').replace('此安装包用于 Apple 芯片 Mac。','此安装包与本机芯片不匹配。').replace('${version}-arm64.local.','${version}-'+arch+'.local.')
    (resources/'bootstrap.sh').write_text(bootstrap);(resources/'bootstrap.sh').chmod(0o755)
    run(['/bin/bash','-n',resources/'bootstrap.sh'])
    executable=macos/'LianbanArchive'
    if binary:
        assert Path(binary).is_file()
        assert all(Path(binary).stat().st_mtime_ns>=(ROOT/name).stat().st_mtime_ns for name in SOURCES[:3]),'Compiled executable is stale'
        shutil.copy2(binary,executable)
    else:
        run(['/usr/bin/xcrun','swiftc','-parse-as-library','-swift-version','5','-module-cache-path',cache/'swift-module-cache','-target',arch+'-apple-macosx12.0','-O','-framework','AppKit','-framework','WebKit',*[ROOT/name for name in SOURCES[:3]],'-o',executable])
    info={'CFBundleName':'连板档案','CFBundleDisplayName':'连板档案','CFBundleIdentifier':'com.lianban.archive.shared','CFBundlePackageType':'APPL','CFBundleExecutable':'LianbanArchive','CFBundleShortVersionString':version,'CFBundleVersion':'.'.join(str(int(item)) for item in version.split('.')[:3]),'CFBundleIconFile':'AppIcon.icns','LSMinimumSystemVersion':'12.0','LSApplicationCategoryType':'public.app-category.finance','LSMultipleInstancesProhibited':True,'NSHighResolutionCapable':True,'NSAppTransportSecurity':{'NSAllowsLocalNetworking':True}}
    (app/'Contents/Info.plist').write_bytes(plistlib.dumps(info,sort_keys=False))
    (resources/'NativeSources.json').write_text(json.dumps(provenance(),indent=2)+'\n')
    run(['/usr/bin/codesign','--force','--sign','-','--timestamp=none',app]);run(['/usr/bin/codesign','--verify','--deep','--strict',app])
    (image/'Applications').symlink_to('/Applications',target_is_directory=True)
    (image/'安装说明.txt').write_text(f'''连板档案 · 私人版 v{version} · 原生独立窗口

将“连板档案.app”放进应用程序或 ~/Applications 后打开。
本应用有自己的窗口、Dock 图标和菜单栏，启动不会打开外部浏览器。
安装包内置 Python 和业务依赖，使用时无需 Codex 或开发环境。
文件导入与导出使用 Mac 原生文件选择框；主动点击外部网站可打开默认浏览器。
使用菜单“退出连板档案”时，仅关闭本应用所属的本机服务。

个人数据及升级快照保留在 ~/Library/Application Support/LianbanArchive，原有数据不被初始库覆盖。
本地签名未经过 Apple 开发者公证，请按 macOS 正常提示操作，不需要关闭系统保护。
''')
    report={'version':version,'architecture':arch,'application':str(app),'image_root':str(image),'payload':str(core),'payload_sha256':sha(core),'bundle_id':bundle['id'],'source_hashes':provenance()}
    STATE.parent.mkdir(exist_ok=True);STATE.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    from storage_space import record_local_build
    try:
        record_local_build(ROOT, bundle['id'])
    except OSError as exc:
        print('本机构建位置未记录：', exc, file=sys.stderr)
    print('NATIVE APP READY:',json.dumps(report,ensure_ascii=False),flush=True)
    return report

def package_app():
    report=json.loads(STATE.read_text());assert provenance()==report['source_hashes'],'Native sources changed after the app was built'
    app=Path(report['application']);run(['/usr/bin/codesign','--verify','--deep','--strict',app])
    target=ROOT/'dist/macos'/f"连板档案-v{report['version']}-{report['architecture']}.dmg"
    target.parent.mkdir(parents=True,exist_ok=True);assert not target.exists(),'Existing installer retained'
    run(['/usr/bin/hdiutil','create','-volname','连板档案 v'+report['version'],'-fs','HFS+','-format','UDZO','-srcfolder',report['image_root'],target])
    run(['/usr/bin/hdiutil','verify',target]);digest=sha(target)
    target.with_suffix('.dmg.sha256').write_text(digest+'  '+target.name+'\n')
    report.update(dmg=str(target),dmg_sha256=digest);STATE.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    print('NATIVE DMG READY:',json.dumps({'dmg':str(target),'sha256':digest},ensure_ascii=False),flush=True)

if __name__=='__main__':
    sys.path.insert(0,str(ROOT))
    parser=argparse.ArgumentParser();parser.add_argument('architecture',choices=['arm64','x86_64']);parser.add_argument('--app-only',action='store_true');parser.add_argument('--package-only',action='store_true');parser.add_argument('--binary',type=Path)
    options=parser.parse_args()
    if options.package_only: package_app()
    else:
        make_app(options.architecture,options.binary)
        if not options.app_only: package_app()
