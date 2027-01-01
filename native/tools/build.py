"""Build native apps on their target OS. Never bundle Codex itself."""
import argparse
import importlib.util
import os
from pathlib import Path
import shutil
import ssl
import subprocess
import sys
import tempfile
import zipfile

NAMES={'channels':'Codex 渠道管理','remote':'Codex 远程','workbench':'Codex 工作台'}
REJECTED_CA='codex-rejected-cas.pem'


def run(*args, **kwargs):
    subprocess.run([str(x) for x in args], check=True, **kwargs)


def ssl_data_args(ssl_file=None):
    """Bundle the extra CA file required by custom Python builds such as Codex runtime."""
    source=Path(ssl_file or ssl.__file__).resolve()
    if not source.is_file():
        return []
    if REJECTED_CA not in source.read_text(encoding='utf8',errors='ignore'):
        return []
    extra=source.with_name(REJECTED_CA)
    if not extra.is_file():
        raise SystemExit(f'当前 Python 的 ssl.py 引用了 {REJECTED_CA}，但该文件缺失，已停止打包以免生成无法联网的程序')
    return ['--add-data',str(extra)+os.pathsep+'.']


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--product',choices=NAMES,default='channels')
    parser.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[2])
    parser.add_argument('--remote-root',type=Path)
    parser.add_argument('--entry',type=Path)
    parser.add_argument('--installer-only',action='store_true')
    parser.add_argument('--out',type=Path)
    args=parser.parse_args()
    root=args.root.resolve()
    out=(args.out or root/'dist').resolve()
    out.mkdir(parents=True,exist_ok=True)
    name=NAMES[args.product]
    entry=args.entry or root/'native/launch.py'
    import codex_desktop
    core=Path(codex_desktop.__file__).parent
    assets=core/'assets'
    licenses='\n\n'.join(p.read_text(encoding='utf8') for p in sorted(assets.glob('*.txt')))
    command=[sys.executable,'-m','PyInstaller','--noconfirm','--clean','--windowed','--name',name,
        '--distpath',str(out),'--workpath',str(root/'native/build'), '--specpath',str(root/'native/build'),
        '--collect-data','codex_desktop','--hidden-import','keyring.backends.Windows','--hidden-import','keyring.backends.macOS',
        '--hidden-import','keyring.backends.SecretService','--exclude-module','PySide6.QtWebEngineCore','--exclude-module','PySide6.QtQml']
    if args.product=='channels':
        command+=['--exclude-module','codex_remote']
    if args.product!='channels':
        remote=args.remote_root.resolve()
        node=shutil.which('node')
        if not node:
            raise SystemExit('Node.js 24 is required to build the remote runtime')
        # Copy an explicit allowlist. No plugin, Skill, account state or Codex executable.
        staging=root/'native/build/remote-runtime'
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True)
        for item in ['server.js','package.json','LICENSE','THIRD_PARTY_NOTICES.md','lib','desktop','shared','licenses']:
            src=remote/item
            if src.is_dir():shutil.copytree(src,staging/item,symlinks=False)
            else:shutil.copy2(src,staging/item)
        modules=remote/'node_modules'
        for pkg in ['ws','node-datachannel','detect-libc']:
            shutil.copytree(modules/pkg,staging/'node_modules'/pkg,ignore=shutil.ignore_patterns('node_modules'))
        binaries=list(modules.glob('@node-datachannel/*'))+list(modules.glob('.pnpm/@node-datachannel*/node_modules/@node-datachannel/*'))
        for pkg in binaries:
            shutil.copytree(pkg,staging/'node_modules/@node-datachannel'/pkg.name,dirs_exist_ok=True)
        if not binaries:raise RuntimeError('Missing node-datachannel platform module')
        for image in ['codex-cloud.png','codex-icon.png']:
            shutil.copy2(remote/image,staging/image)
        command+=['--collect-data','codex_remote','--hidden-import','codex_remote.panel','--add-data',str(staging)+os.pathsep+'remote-runtime',
                  '--add-binary',node+os.pathsep+'node']
        licenses+='\n\n'+(remote/'LICENSE').read_text(encoding='utf8')+'\n\n'+(remote/'licenses/v1.8.0-MIT.txt').read_text(encoding='utf8')
    # Ship the license files belonging to the actual versions in this build.
    import importlib.metadata as metadata
    bundle=root/'native/build/distribution-licenses'
    bundle.mkdir(parents=True,exist_ok=True)
    python_license=Path(sys.base_prefix)/'LICENSE.txt'
    if not python_license.exists():python_license=Path(os.__file__).parent/'LICENSE.txt'
    if python_license.exists():shutil.copyfile(python_license,bundle/'Python.txt')
    for package in ('keyring','platformdirs','qrcode','tomlkit','pillow','pyinstaller','jaraco.classes',
                    'jaraco.context','jaraco.functools','more-itertools','pywin32-ctypes','SecretStorage','cryptography','jeepney','cffi','pycparser','packaging','zipp','importlib-metadata'):
        try:pkg=metadata.distribution(package)
        except metadata.PackageNotFoundError:continue
        for f in pkg.files or []:
            if f.name.upper().startswith(('LICENSE','COPYING','NOTICE')) and '.dist-info' in str(f):
                notice_file=Path(pkg.locate_file(f))
                if notice_file.is_file():shutil.copyfile(notice_file,bundle/(package+'-'+f.name+'.txt'))
    command+=['--add-data',str(bundle)+os.pathsep+'distribution-licenses']
    command+=ssl_data_args()
    icon=assets/'app.ico'
    if icon.exists() and sys.platform=='win32':command+=['--icon',str(icon)]
    command.append(str(entry.resolve()))
    if not args.installer_only:run(*command)
    if sys.platform=='win32':
        with tempfile.TemporaryDirectory(dir=root/'native/build') as temp:
            temp=Path(temp)
            with zipfile.ZipFile(temp/'payload.zip','w',zipfile.ZIP_DEFLATED) as archive:
                for path in (out/name).rglob('*'):
                    if path.is_file():archive.write(path,path.relative_to(out/name))
            (temp/'licenses.txt').write_text(licenses,encoding='utf8')
            source=(Path(__file__).parent/'setup.cs').read_text(encoding='utf8').replace('PRODUCT_NAME',name).replace('PRODUCT_ID',args.product).replace('PRODUCT_VERSION',{'channels':'4.0.0','remote':'2.0.0','workbench':'1.0.0'}[args.product])
            (temp/'setup.cs').write_text(source,encoding='utf-8-sig')
            compiler=Path(os.environ['WINDIR'])/'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
            run(compiler,'/win32icon:'+str(icon),'/nologo','/target:winexe','/platform:x64','/out:'+str(out/(name+'-安装程序.exe')),
                '/reference:System.Windows.Forms.dll','/reference:System.Drawing.dll','/reference:System.IO.Compression.dll',
                '/reference:Microsoft.CSharp.dll','/resource:'+str(temp/'payload.zip')+',payload.zip',
                '/resource:'+str(temp/'licenses.txt')+',licenses.txt',temp/'setup.cs')
    elif sys.platform=='darwin':
        with tempfile.TemporaryDirectory(dir=root/'native/build') as folder:
            shutil.copytree(out/(name+'.app'),Path(folder)/(name+'.app'),symlinks=True)
            (Path(folder)/'Applications').symlink_to('/Applications')
            run('hdiutil','create','-volname',name,'-srcfolder',folder,'-ov',out/(name+'.dmg'))
    else:
        appdir=out/(name+'.AppDir')
        appdir.mkdir(exist_ok=True)
        dest=appdir/'usr/lib'/args.product
        dest.parent.mkdir(parents=True,exist_ok=True)
        shutil.copytree(out/name,dest,dirs_exist_ok=True)
        apprun=appdir/'AppRun'
        apprun.write_text('#!/bin/sh\nHERE="$(dirname "$(readlink -f "$0")")"\nexec "$HERE/usr/lib/'+args.product+'/'+name+'" "$@"\n',encoding='utf8')
        apprun.chmod(0o755)
        shutil.copy2(assets/'app.png',appdir/'codex-suite.png')
        (appdir/'codex-suite.desktop').write_text('[Desktop Entry]\nType=Application\nName='+name+'\nExec=AppRun\nIcon=codex-suite\nCategories=Development;\n',encoding='utf8')
        run(os.environ.get('APPIMAGETOOL','appimagetool'),'--appimage-extract-and-run',appdir,out/(name+'.AppImage'))
    print('Built:',out)


if __name__=='__main__':main()
