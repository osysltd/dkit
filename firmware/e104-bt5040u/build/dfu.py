"""Host-only official Nordic standalone tool and license pin checks."""
import inputs

require = inputs.require


def tool_record(manifest, owner):
    record = manifest['build']['dfu']['tool']
    require(set(record) == {'method', 'version', 'source', 'input', 'provenance', 'license'}, 'invalid DFU tool fields')
    require(record['method'] == 'official_release_standalone' and record['version'] == '6.1.7', 'unsupported DFU tool method/version')
    expected_source = {'repository': 'https://github.com/NordicSemiconductor/pc-nrfutil',
                       'commit': '804bc0ffa9929d4c74238eb7abdfb62ad660e122',
                       'tree': 'c7bb843a5a51bd3ff2ddbe43a0770eb581c6c986'}
    require(record['source'] == expected_source, 'DFU tool source differs')
    item = record['input']
    require(item == {'path': 'nrfutil-6.1.7-linux',
                     'url': 'https://github.com/NordicSemiconductor/pc-nrfutil/releases/download/v6.1.7/nrfutil-linux',
                     'bytes': 26071480, 'sha256': 'f45cf2f552d2ccbe5dc045a1e0725415d7e65c7ebd813ad4555f21c448cf8065'},
            'DFU release asset pin differs')
    notice = record['license']
    require(notice == {'name': 'Nordic Semiconductor custom five-clause license', 'path': 'LICENSE.nrfutil.txt',
                       'url': 'https://raw.githubusercontent.com/NordicSemiconductor/pc-nrfutil/804bc0ffa9929d4c74238eb7abdfb62ad660e122/LICENSE',
                       'bytes': 1929, 'sha256': 'afe8f69a289b1da0c811b1b9b04e23204d82e87c90d0d7657aaf406326407ce9'},
            'DFU license pin differs')
    inputs.verify.check_file(owner, notice['path'], notice)
    require(record['provenance'] == {
        'publisher': 'NordicSemiconductor GitHub release v6.1.7', 'upstream_published_binary_digest': None,
        'binary_sha256_origin': 'self_computed_after_official_TLS_release_download',
        'source_binary_rebuild_equivalence': 'not_established', 'bundle_dependency_SBOM': 'not_published_in_release_metadata'},
        'DFU provenance declaration differs')
    return record

