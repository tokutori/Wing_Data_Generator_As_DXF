"""Pure naming and job planning for separate cloud outputs.

The source folder's name is deliberately irrelevant: runtime resolves sibling
folders from the selected DataFile's parent folder, using OUTPUT_FOLDERS here.
"""

import re
import unicodedata


OUTPUT_FOLDERS = {'balsa': '補強用バルサ', 'triangle': '三角バルサ', 'cnc': 'CNC'}
MASTER_AFTER_FOLDER = 'マスター（穴あけ後）'


def output_name(source_name, kind):
    """Keep the original ``○番翼-△`` text and replace its remaining suffix.

Recognition follows balsa_geometry.parse_rib_number's NFKC rules, but returned
names retain the source spelling (including fullwidth digits and leading zeros).
"""
    if kind not in OUTPUT_FOLDERS:
        raise ValueError('出力の種類を認識できません: ' + str(kind))
    if not isinstance(source_name, str):
        raise ValueError('元ファイル名が文字列ではありません。')
    source = source_name.strip()
    name = unicodedata.normalize('NFKC', source)
    matches = list(re.finditer(r'番翼\s*-\s*([0-9]+)', name))
    if name.count('番翼') != 1 or len(matches) != 1 or matches[0].start() <= 0:
        raise ValueError('元ファイル名「○○番翼-番号」から保存名を一意に決められません: ' + source)
    match = matches[0]
    if re.match(r'\s*(?:[.\-+/,~〜～_]\s*[0-9]|[eE][+-]?[0-9])', name[match.end():]):
        raise ValueError('小数・範囲・複数番号を単一の翼番号として扱えません: ' + source)

    # Mapping via normalized prefixes also handles compatibility characters in
    # the wing label without rewriting any part of the original prefix.
    normalized_prefix = name[:match.end()]
    for end in range(1, len(source) + 1):
        if unicodedata.normalize('NFKC', source[:end]) == normalized_prefix:
            return source[:end] + OUTPUT_FOLDERS[kind]
    raise ValueError('翼番号の文字境界を特定できません: ' + source)


def expand_jobs(records, options, *, include_cnc=False, include_master_after=False, pair_balsa=False):
    """Return one output job per selected source and output kind.

    Existing catalog fields (notably version and folder) still describe the
    source. source_* aliases are explicit for consumers that display output
    name/id. This function neither changes input records nor touches Fusion.
    """
    kinds = [kind for option, kind in (('add_offsets', 'balsa'), ('triangle', 'triangle'))
             if options.get(option, False)]
    if not kinds:
        raise ValueError('補強用バルサまたは三角バルサを1つ以上選択してください。')
    sources = {}
    for record in records:
        source_id = record.get('id')
        if not isinstance(source_id, str) or not source_id:
            raise ValueError('元ファイルの ID がありません。一覧を更新してください。')
        if source_id in sources and sources[source_id] != record:
            raise ValueError('同じ元ファイルの情報が一致しません。一覧を更新してください。')
        sources.setdefault(source_id, dict(record))
    jobs = []
    for source_id, record in sources.items():
        for kind in kinds + (['cnc'] if include_cnc else []):
            job = dict(record)
            try:
                name = output_name(record.get('name'), kind)
            except ValueError as error:
                # Keep unrelated files visible in results without blocking valid
                # wing files selected from the same folder. Never invent a name.
                name = str(record.get('name', source_id))+' / '+OUTPUT_FOLDERS[kind]
                job['preparation_error'] = str(error)
            job.update(id=source_id + '::' + kind,
                       name=name,
                       source_id=source_id, source_name=record['name'],
                       source_version=record.get('version'),
                       source_folder=record.get('folder', ''), kind=kind,
                       output_folder_name=OUTPUT_FOLDERS[kind])
            if kind == 'cnc':
                job['dependencies'] = [source_id+'::'+value for value in kinds]
            elif pair_balsa and len(kinds) == 2 and 'preparation_error' not in job:
                if kind == 'balsa':
                    job['followup_job_id'] = source_id+'::triangle'
                else:
                    job['reuse_job_id'] = source_id+'::balsa'
            jobs.append(job)
            if kind == 'cnc' and include_master_after:
                mirror = dict(job, id=source_id+'::master_after',
                              name=(name[:-3]+MASTER_AFTER_FOLDER
                                    if 'preparation_error' not in job else str(record['name'])+' / '+MASTER_AFTER_FOLDER),
                              output_folder_name=MASTER_AFTER_FOLDER,
                              dependencies=list(job['dependencies']),
                              reuse_job_id=job['id'])
                job['followup_job_id'] = mirror['id']
                jobs.append(mirror)
    return jobs


def unique_name(desired, existing_names):
    """Keep existing cloud files and choose the lowest free `` (N)`` suffix."""
    if not isinstance(desired, str) or not desired.strip():
        raise ValueError('保存するファイル名がありません。')
    # Conservatively regard equivalent Unicode spelling and case as occupied;
    # this avoids introducing visually indistinguishable duplicate cloud names.
    def key(name):
        if not isinstance(name, str):
            raise ValueError('既存ファイル名が文字列ではありません。')
        return unicodedata.normalize('NFKC', name).casefold()
    occupied = {key(name) for name in existing_names}
    if key(desired) not in occupied:
        return desired
    number = 2
    while key('{} ({})'.format(desired, number)) in occupied:
        number += 1
    return '{} ({})'.format(desired, number)


def matching_outputs(desired, files):
    """Match equivalent names, never select a numbered backup by guesswork."""
    key = lambda value: unicodedata.normalize('NFKC', value).casefold()
    return [item for item in files if key(item.name) == key(desired)]
