"""Strict mapping of supported learning manifests to AU shadow terms.

This module does not add arms to the runner or alter the static registry.
"""
from dataclasses import dataclass

from au_hypothesis_forward import Term


@dataclass(frozen=True)
class CompiledArm:
    arm_id: str
    term: Term
    same_mechanism_as: str


def mappable_templates():
    return ('days_ind',)


def compile_au_arm(manifest):
    if not isinstance(manifest, dict):
        raise ValueError('manifest must be an object')
    obj = manifest.get('dsl')
    if not isinstance(obj, dict):
        raise ValueError('manifest DSL missing')
    if obj.get('domain') != 'au':
        raise ValueError('cross-domain template is not an AU arm')
    if obj.get('template_id') not in mappable_templates():
        raise ValueError('unsupported AU template: ' + str(obj.get('template_id')))
    cohort = obj.get('cohort')
    if not isinstance(cohort, list) or len(cohort) != 1:
        raise ValueError('exactly one cohort is required')
    if cohort != ['days:隔 36–89 日']:
        raise ValueError('unsupported days_ind cohort')
    if obj.get('direction') != 'model_over' or obj.get('params') != {}:
        raise ValueError('days_ind requires model_over and empty params')
    arm_id = manifest.get('arm_id')
    if not isinstance(arm_id, str) or not arm_id or arm_id == 'EXP-20261201-07':
        raise ValueError('new arm ID required; old arm and verdict cannot be reused')
    return CompiledArm(arm_id, Term('days36_89', 'ind', 'days_since_last', bin='隔 36–89 日'),
                       'EXP-20261201-07')
