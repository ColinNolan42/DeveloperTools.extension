# -*- coding: ascii -*-
"""Builds comcheck_fields.json from PNNL's COMcheck data schema.

COMcheck Web hands back a saved project with yes / no fields as 0 and 1, some
numbers as text and some required fields blank, then refuses that same project
when a report is asked for. The table says which fields those are, model by model.

Source: comcheck_api/schemas/comCheck.schema.json in
github.com/pnnl/comcheckweb-api-python (BSD 2-Clause, Copyright Battelle
Memorial Institute 2026, full text in comcheck_fields.LICENSE.txt, which shall
ship with the table). Run again when COMcheck starts refusing projects:

    python _build_comcheck_fields.py path/to/comCheck.schema.json
"""

import io
import json
import os
import sys


def _ref(prop):
    return prop['$ref'].rsplit('/', 1)[-1] if '$ref' in prop else None


def _resolve(prop, defs):
    while '$ref' in prop:
        rest = dict((k, v) for k, v in prop.items() if k != '$ref')
        prop = dict(defs[_ref(prop)], **rest)
    return prop


def _allows_null(prop, defs):
    prop = _resolve(prop, defs)
    for key in ('anyOf', 'oneOf'):
        if key in prop:
            return any(_allows_null(p, defs) for p in prop[key])
    if 'enum' in prop:
        return None in prop['enum']
    kind = prop.get('type')
    if kind is None:
        return 'properties' not in prop and 'items' not in prop
    return kind == 'null' or (isinstance(kind, list) and 'null' in kind)


def _child(prop, defs):
    """The model held by a field, directly, in a list or in an anyOf."""
    options = [prop, prop.get('items') or {}]
    options += prop.get('anyOf', []) + prop.get('oneOf', [])
    for option in options:
        name = _ref(option)
        if name and 'properties' in defs[name]:
            return name
    return None


def build(schema):
    defs = schema['definitions']
    table = {}
    for model, spec in sorted(defs.items()):
        if 'properties' not in spec:
            continue
        rule = {'yes_no': [], 'number': [], 'default': {}, 'drop': [], 'child': {}}
        required = spec.get('required', [])
        for field, prop in sorted(spec['properties'].items()):
            full = _resolve(prop, defs)
            kind = full.get('type')
            kinds = kind if isinstance(kind, list) else [kind]
            if 'boolean' in kinds and 'integer' not in kinds:
                rule['yes_no'].append(field)
            if (set(kinds) & set(['number', 'integer'])
                    and not set(kinds) & set(['string', 'boolean'])):
                rule['number'].append(field)
            child = _child(prop, defs)
            if child:
                rule['child'][field] = child
            if not _allows_null(prop, defs) and field != 'assemblyType':
                if full.get('default') is not None:
                    rule['default'][field] = full['default']
                elif field not in required:
                    rule['drop'].append(field)
        if spec.get('additionalProperties') is False:
            rule['known'] = sorted(spec['properties'])
        table[model] = rule
    return {'source': 'pnnl/comcheckweb-api-python comCheck.schema.json, '
                      'version %s. BSD 2-Clause, Copyright Battelle Memorial '
                      'Institute 2026, see comcheck_fields.LICENSE.txt.' % schema.get('version'),
            'models': table}


if __name__ == '__main__':
    with io.open(sys.argv[1], encoding='utf-8') as f:
        built = build(json.load(f))
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       'comcheck_fields.json')
    with io.open(out, 'w', encoding='utf-8', newline='\n') as f:
        f.write(json.dumps(built, indent=1, sort_keys=True) + '\n')
    print('%d models written to %s' % (len(built['models']), out))
