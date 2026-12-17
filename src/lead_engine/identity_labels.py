"""Validate a private, independently adjudicated cohort without emitting any labels."""
import argparse
from collections import Counter
import json
from pathlib import Path

from .contact_benchmark import norm
from .titles import linkedin_reference

CASE_TYPES = ('manufacturing', 'wholesale', 'distribution', 'ambiguous_name', 'namesake', 'subsidiary')
MIN_COMPANIES = 30


def _text(value):
    return isinstance(value, str) and bool(value.strip()) and value == value.strip()


def _unique(values):
    return len(set(values)) == len(values)


def _string_list(values):
    return isinstance(values, list) and all(map(_text, values)) and _unique(values)


def _valid_label(label):
    if not isinstance(label, dict) or set(label) != {'id', 'family', 'negative', 'person', 'case_types'}:
        return False
    if not (_text(label['id']) and _text(label['family']) and type(label['negative']) is bool):
        return False
    tags = label['case_types']
    if not _string_list(tags) or not tags or not set(tags) <= set(CASE_TYPES):
        return False
    person = label['person']
    if (not isinstance(person, dict) or set(person) != {'first', 'last', 'profile'}
            or not all(isinstance(value, str) and value == value.strip() for value in person.values())):
        return False
    if label['negative']:
        return not any(person.values())
    return bool(person['first'] and person['last']
                and (not person['profile'] or linkedin_reference(person['profile'])))


def check(data, development):
    """Return counts only, including validation failure counts."""
    if (not isinstance(data, dict) or set(data) != {'labels', 'excluded_ids'}
            or not isinstance(data['labels'], list) or not _string_list(data['excluded_ids'])
            or not _string_list(development) or not _unique(list(map(norm, development)))):
        return {'schema_errors': 1}
    labels = data['labels']
    valid = [label for label in labels if _valid_label(label)]
    if len(valid) != len(labels):
        return {'schema_errors': len(labels) - len(valid)}
    ids = {label['id'] for label in labels}
    families = {norm(label['family']) for label in labels}
    cases = Counter(tag for label in labels for tag in label['case_types'])
    negatives = sum(label['negative'] for label in labels)
    counts = dict(companies=len(ids), families=len(families), excluded=len(data['excluded_ids']),
                  positive=len(labels) - negatives, negative=negatives,
                  case_counts={tag: cases[tag] for tag in CASE_TYPES})
    counts['errors'] = dict(
        below_minimum=int(len(ids) < MIN_COMPANIES),
        duplicate_ids=len(labels) - len(ids),
        excluded_overlap=len(ids & set(data['excluded_ids'])),
        development_overlap=len(families & set(map(norm, development))),
        missing_case_types=sum(not cases[tag] for tag in CASE_TYPES) + int(not negatives),
        missing_positive_cases=int(negatives == len(labels)),
    )
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('labels', type=Path)
    parser.add_argument('--development-families', type=Path, required=True)
    args = parser.parse_args()
    try:
        labels = json.loads(args.labels.read_text(encoding='utf-8'))
        development = json.loads(args.development_families.read_text(encoding='utf-8'))
    except (OSError, ValueError, RecursionError):
        counts = {'input_errors': 1}
    else:
        counts = check(labels, development)
    print(json.dumps(counts, sort_keys=True))
    raise SystemExit(int(any(counts.get('errors', counts).values())))
