"""Read profile roundoff at proven native vertices or endpoint/line contacts.

Only serialized working coordinates change. Source curves/points are untouched.
A disconnected gap is never joined by distance tolerance alone.
"""
import math


def _near(a, b, tolerance, context=()):
    # A small result coordinate can have more ulps of cancellation error than
    # its large input coordinates. Bound roundoff by those source coordinates,
    # separately for each axis, and always retain Fusion's absolute cap.
    return math.dist(a, b) <= tolerance and all(
        abs(x-y) <= 4*max(math.ulp(value[k]) for value in (a,b,*context))
        for k,(x,y) in enumerate(zip(a,b)))


def _endpoint(point, line, tolerance, context=()):
    matches = [(key, tuple(line[key]), line.get(key+'_vertex')) for key in ('start', 'end')
               if _near(point, line[key], tolerance, (*context,line['start'],line['end']))]
    if len(matches) != 1 or type(matches[0][2]) is not int:
        return None
    return matches[0]


def _interior_parameter(point, line, tolerance, context):
    """An actual source endpoint must also lie on the other source interval."""
    a,b=line['start'],line['end']
    vector=[y-x for x,y in zip(a,b)];length2=sum(v*v for v in vector)
    if length2 <= tolerance*tolerance:return None
    parameter=sum((p-x)*v for p,x,v in zip(point,a,vector))/length2
    endpoint_limit=tolerance/math.sqrt(length2)
    if not endpoint_limit < parameter < 1-endpoint_limit:return None
    calculated=[x+parameter*v for x,v in zip(a,vector)]
    return parameter if _near(point,calculated,tolerance,context) else None


def canonical_junctions(segments, lines_by_index, tolerance):
    """Read a unique native contact back into serialized profile intervals.

    Full endpoints require the same SketchPoint identity and coordinates. A
    partial interval may use an endpoint from the adjacent source only when
    that native point lies strictly inside its supporting source line and all
    profile/native discrepancies are within input-scaled arithmetic roundoff.
    This never changes a native line, moves a point or closes an uncertain gap.
    """
    result = [dict(segment) for segment in segments]
    changes = []
    for index, (a, b) in enumerate(zip(result, result[1:]+result[:1])):
        if tuple(a['end']) == tuple(b['start']):continue
        first_line,second_line=lines_by_index[a['line']],lines_by_index[b['line']]
        context=tuple(line[key] for line in (first_line,second_line) for key in ('start','end'))
        first = _endpoint(a['end'], first_line, tolerance, context)
        second = _endpoint(b['start'], second_line, tolerance, context)
        kind=None
        if first and second:
            if first[2] != second[2] or first[1] != second[1]:continue
            point,vertex=first[1:];ta=0. if first[0]=='start' else 1.;tb=0. if second[0]=='start' else 1.
            kind='shared_native_vertex'
        elif first or second:
            native=first or second;point,vertex=native[1:]
            other_point=b['start'] if first else a['end']
            other_line=second_line if first else first_line
            if not _near(other_point,point,tolerance,context):continue
            parameter=_interior_parameter(point,other_line,tolerance,context)
            if parameter is None:continue
            ta=(0. if first[0]=='start' else 1.) if first else parameter
            tb=(0. if second[0]=='start' else 1.) if second else parameter
            kind='native_endpoint_on_source_interval'
        else:continue
        changes.append(dict(after_segment=index, source_vertex=vertex,
            previous_line=a['line'], next_line=b['line'], previous_end=list(a['end']),
            next_start=list(b['start']), source_coordinates=list(point),
            distance_cm=math.dist(a['end'], b['start']),basis=kind))
        a['end'] = b['start'] = point
        a['t_end'],b['t_start']=ta,tb
    return result, changes
