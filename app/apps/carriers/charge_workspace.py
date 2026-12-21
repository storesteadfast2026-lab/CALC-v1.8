from collections import defaultdict
from itertools import combinations
from re import fullmatch

from django.core.exceptions import PermissionDenied
from django.utils.crypto import constant_time_compare, salted_hmac
from django.utils.translation import gettext as _

from apps.rates.models import CarrierOverlengthBreak, CarrierTailgateCharge

from .models import ClientCarrierConfig


class CarrierCharges:
    sections_config = (
        ('overlength', CarrierOverlengthBreak, _('Overlength breaks'), _('Add break'), (
            ('tier', _('Tier')),
            ('length_from_m', _('From (m)')),
            ('length_to_m', _('To (m)')),
            ('charge', _('Charge ($)')),
        )),
        ('tailgate', CarrierTailgateCharge, _('Tailgate charges'), _('Add charge'), (
            ('minimum_charge', _('Minimum ($)')),
            ('per_subsequent_charge', _('Per subsequent ($)')),
            ('hand_unload_charge', _('Hand unload ($)')),
        )),
    )

    def __init__(self, site, request, *, saving):
        self.request = request
        self.data = request.POST if saving else {}
        self.saving = saving
        self.admins = {kind: site.get_model_admin(model) for kind, model, *_ in self.sections_config}
        self.can_write = any(model_admin.has_change_permission(request) or model_admin.has_add_permission(request)
                             for model_admin in self.admins.values())
        self.forms = []
        self.has_add_rows = False
        self.snapshot = ''
        self.by_carrier = defaultdict(list)
        self.accounts = defaultdict(set)
        self.drafts = defaultdict(list)
        for key in self.data:
            match = fullmatch(r'(new-(overlength|tailgate)-([0-9]+)-[0-9]+)-(?:tier|minimum_charge)', key)
            if match:
                prefix, kind, carrier_id = match.groups()
                self.drafts[kind, int(carrier_id)].append(prefix)

    def load(self, carriers, db):
        carrier_ids = [carrier.pk for carrier in carriers]
        values = []
        if any(model_admin.has_add_permission(self.request) for model_admin in self.admins.values()):
            configs = ClientCarrierConfig.objects.using(db).filter(carrier_service__carrier_id__in=carrier_ids)
            for carrier_id, account_id in configs.values_list('carrier_service__carrier_id', 'client_id'):
                self.accounts[carrier_id].add(account_id)
        for kind, _, _, _, columns in self.sections_config:
            model_admin = self.admins[kind]
            fields = [field for field, _ in columns]
            queryset = model_admin.get_queryset(self.request).using(db).filter(carrier_id__in=carrier_ids)
            order = ('carrier_id', 'length_from_m', 'tier', 'pk') if kind == 'overlength' else ('carrier_id', 'pk')
            queryset = queryset.order_by(*order)
            if self.saving:
                queryset = queryset.select_for_update()
            for row in queryset:
                self.by_carrier[kind, row.carrier_id].append(row)
                self.accounts[row.carrier_id].add(row.client_id)
                values.append((kind, row.pk, row.carrier_id, row.client_id, [getattr(row, field) for field in fields]))
        scopes = sorted((carrier_id, sorted(ids)) for carrier_id, ids in self.accounts.items())
        self.snapshot = salted_hmac('carriers.admin.charges', repr((values, scopes))).hexdigest()

    def is_stale(self):
        if not self.saving:
            return False
        submitted = self.data.get('charge_snapshot')
        if submitted is None:
            return any(key.startswith(('overlength-', 'tailgate-', 'new-overlength-', 'new-tailgate-'))
                       for key in self.data)
        return not constant_time_compare(self.snapshot, submitted)

    def sections(self, carrier):
        sections = []
        for kind, model, title, add_label, columns in self.sections_config:
            model_admin = self.admins[kind]
            can_view = model_admin.has_view_or_change_permission(self.request)
            can_add = model_admin.has_add_permission(self.request)
            drafts = self.drafts[kind, carrier.pk]
            if drafts and not can_add:
                raise PermissionDenied
            if not (can_view or can_add):
                continue
            fields = [field for field, _ in columns]
            records = self.by_carrier[kind, carrier.pk]
            rows = []
            for record in records:
                if not model_admin.has_view_or_change_permission(self.request, record):
                    continue
                if model_admin.has_change_permission(self.request, record):
                    form = self.make_form(model_admin, fields, record, f'{kind}-{record.pk}')
                    self.forms.append((model_admin, form))
                    rows.append({'form': form, 'pk': record.pk})
                else:
                    rows.append({'values': [getattr(record, field) for field in fields], 'pk': record.pk})

            accounts = self.accounts[carrier.pk]
            new_form = None
            account_id = next(iter(accounts)) if len(accounts) == 1 else None
            if can_add and account_id and (kind == 'overlength' or not records):
                for prefix in drafts:
                    form = self.make_form(model_admin, fields, model(carrier=carrier, client_id=account_id), prefix)
                    self.forms.append((model_admin, form))
                    rows.append({'form': form, 'draft': True})
                new_form = self.make_form(
                    model_admin, fields, model(carrier=carrier, client_id=account_id),
                    f'new-{kind}-{carrier.pk}-__index__',
                )
                self.has_add_rows = True
            elif drafts:
                raise PermissionDenied
            sections.append({
                'kind': kind, 'title': title, 'add_label': add_label, 'columns': columns,
                'rows': rows, 'new_form': new_form, 'show_record_number': len(accounts) > 1,
                'needs_account': can_add and account_id is None,
            })
        return sections

    def make_form(self, model_admin, fields, instance, prefix):
        data = self.data if any(f'{prefix}-{field}' in self.data for field in fields) else None
        form_class = model_admin.get_form(self.request, instance if instance.pk else None, fields=fields)
        if isinstance(instance, CarrierOverlengthBreak):
            # Validate all proposed breaks together after the individual forms are cleaned.
            instance._validate_overlap_in_workspace = True
        return form_class(data, instance=instance, prefix=prefix, use_required_attribute=False)

    @property
    def bound_forms(self):
        return [(model_admin, form) for model_admin, form in self.forms if form.is_bound]

    def is_valid(self):
        changed = [form for _, form in self.bound_forms if form.instance.pk is None or form.has_changed()]
        if not all([form.is_valid() for form in changed]):
            return False

        groups = defaultdict(list)
        edited = {id(form.instance): form for form in changed}
        for (kind, carrier_id), records in self.by_carrier.items():
            for record in records:
                groups[kind, carrier_id, record.client_id].append(record)
        for form in changed:
            record = form.instance
            if record.pk is None:
                kind = 'overlength' if isinstance(record, CarrierOverlengthBreak) else 'tailgate'
                groups[kind, record.carrier_id, record.client_id].append(record)

        valid = True
        for key, records in groups.items():
            kind = key[0]
            for left, right in combinations(records, 2):
                if id(left) not in edited and id(right) not in edited:
                    continue
                message = None
                if kind == 'tailgate':
                    message = _('Only one tailgate record can be saved for this account.')
                elif left.tier == right.tier:
                    message = _('Two breaks for the same account cannot use the same tier.')
                elif left.overlaps(right):
                    message = _('The length bands overlap.')
                if message:
                    valid = False
                    for record in (left, right):
                        if id(record) in edited:
                            edited[id(record)].add_error(None, message)
        return valid
