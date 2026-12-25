#!/usr/bin/env python3
"""Build and clean-unpack a candidate (NOT_RELEASE) or the final release from
the exact Git checkout. The original source tree and the release policy are
never modified. The final release needs ci/release_evidence_<version>.json whose
source_fingerprint matches the staged AI_SMM_Work_Architecture_A75 exactly.
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import shutil
import sys
import tempfile
import zipfile
from verify_tree import verify

ROOT=Path(__file__).resolve().parents[1]
SOURCE=ROOT/'AI_SMM_Work_Architecture_A75'
FOLDER_NAME='AI_SMM_Work_Architecture_A75'


_IGNORE=shutil.ignore_patterns('.git','__pycache__','.venv','.pytest_cache','VALIDATION_RESULTS',
                               'PACKAGE_MANIFEST.json','*.pyc')


def source_fingerprint():
    """The release_guard fingerprint of the tree exactly as it would be packaged."""
    sys.path.insert(0,str(SOURCE))
    import release_guard
    with tempfile.TemporaryDirectory(prefix='smm-fp-') as folder:
        stage=Path(folder)/FOLDER_NAME
        shutil.copytree(SOURCE,stage,ignore=_IGNORE)
        return release_guard._content_fingerprint(release_guard._inventory(stage))


def build(output:Path,archive_name:str='AI_SMM_CLOUD_CANDIDATE_NEEDS_REAL_TEST.zip',
          mode:str='acceptance',evidence:Path|None=None):
    status=verify()
    if status['status']!='PASS':
        raise RuntimeError('source tree is not ready: '+repr(status['errors']))
    sys.path.insert(0,str(SOURCE))
    import release_guard
    output=output.resolve()
    output.mkdir(parents=True,exist_ok=True)
    archive=output/archive_name
    extracted=output/'candidate' / FOLDER_NAME
    if extracted.exists():
        raise FileExistsError('clean extracted candidate already exists: '+str(extracted))
    with tempfile.TemporaryDirectory(prefix='smm-stage-') as folder:
        stage=Path(folder)/FOLDER_NAME
        # Exclude the previous manifest: release_guard regenerates one for the
        # new frozen snapshot, so stale signatures cannot be silently reused.
        shutil.copytree(SOURCE,stage,ignore=_IGNORE)
        verdict=release_guard.package(stage,archive,mode,evidence)
    verified=release_guard.verify(archive)
    if verified.get('status')!='PASS' or verified.get('profile')!=mode:
        raise RuntimeError('freshly built candidate archive did not verify')
    extracted.parent.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(archive) as z:
        names=z.namelist()
        if any(not name.startswith(FOLDER_NAME+'/') for name in names):
            raise RuntimeError('unexpected archive root')
        z.extractall(extracted.parent)
    # The original project's tree guard verifies every installed byte.
    tree=release_guard.verify_tree(extracted)
    if tree.get('status')!='PASS':
        raise RuntimeError('clean unpack did not verify: '+repr(tree))
    report={'status':'PASS','archive':str(archive),'clean_candidate':str(extracted),
            'source_preflight_fingerprint':status['fingerprint_sha256'],
            'candidate_zip_sha256':verified['zip_sha256'],
            'candidate_source_fingerprint':verified['source_fingerprint'],
            'profile':mode,'release_status':'RELEASE_APPROVED' if mode=='release' else 'NOT_RELEASE'}
    (output/'build_candidate.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    return report


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',type=Path,default=ROOT/'ci_evidence'/'packaged_candidate')
    parser.add_argument('--release-name',action='store_true',
                        help='name the ZIP after version_info: AI_SMM_Manager_<version>_NOT_RELEASE.zip')
    parser.add_argument('--release',action='store_true',
                        help='final release profile: AI_SMM_Manager_<version>.zip with ci/release_evidence_<version>.json')
    parser.add_argument('--print-fingerprint',action='store_true',
                        help='print the source fingerprint to record in the release evidence')
    a=parser.parse_args()
    try:
        if a.print_fingerprint:
            print(source_fingerprint())
            return 0
        name='AI_SMM_CLOUD_CANDIDATE_NEEDS_REAL_TEST.zip'
        mode,evidence='acceptance',None
        if a.release_name or a.release:
            sys.path.insert(0,str(SOURCE))
            from version_info import APP_VERSION
            name=f'AI_SMM_Manager_{APP_VERSION}_NOT_RELEASE.zip'
            if a.release:
                if '-' in APP_VERSION:
                    raise ValueError('candidate versions are never built with the release profile: '+APP_VERSION)
                name=f'AI_SMM_Manager_{APP_VERSION}.zip'
                mode,evidence='release',ROOT/'ci'/f'release_evidence_{APP_VERSION}.json'
        print(json.dumps(build(a.output,name,mode,evidence),indent=2))
        return 0
    except (OSError,ValueError,RuntimeError,zipfile.BadZipFile,ImportError) as exc:
        print('BLOCKED:',str(exc),file=sys.stderr)
        return 2

if __name__=='__main__':raise SystemExit(main())
