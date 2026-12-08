from .models import Carrier


def carrier_names(codes):
    return dict(Carrier.objects.filter(code__in=set(codes)).values_list('code', 'name'))
