# distutils: language = c++
from cpython.mem cimport PyMem_Malloc, PyMem_Free
from array import array
from datetime import datetime

cdef extern from "gx_core.hpp":
    double standard_error(double,double,double,double,bint)
    bint duplicate(double,double,int,int,int,bint)
    double relevance(int,int,double,double,double,double,int,bint,double)
    cdef struct Evidence:
        double score
        int hits
        Py_ssize_t index
    void rank_evidence(Evidence*,Py_ssize_t) noexcept nogil
    int candidates(int,int,const int*,const int*,int,int*,int*) noexcept nogil

def significance(double a,double b,double na,double nb,bint nps):
    if na<=0 or nb<=0: return None,None
    se=standard_error(a,b,na,nb,nps)
    if se<=0: return None,None
    return round(float((b-a)/se),2),round(float(1.96*se),1)

def is_duplicate(r,p,shared,total,overlap,title):
    return duplicate(r,p,shared,total,overlap,title)

def score(terms,focus,cosine,bm,peak,brand,position,boiler,dense):
    return relevance(terms,focus,cosine,bm,peak,brand,position,boiler,0. if dense is None else dense)

def ranked(list rows):
    cdef Py_ssize_t n=len(rows),i
    if n<2: return rows
    cdef Evidence *buf=<Evidence*>PyMem_Malloc(n*sizeof(Evidence))
    if buf==NULL: raise MemoryError()
    try:
        for i in range(n):
            buf[i].score=rows[i]['hybrid_score']
            buf[i].hits=rows[i]['lexical_hits']
            buf[i].index=i
        with nogil:
            rank_evidence(buf,n)
        return [rows[buf[i].index] for i in range(n)]
    finally:
        PyMem_Free(buf)

def candidate_pairs(rows,brands,date_key,int window):
    cdef int n=len(rows),i,j,k,m,count
    cdef int[::1] days=array('i',[0])*n
    cdef int[::1] seen=array('i',[0])*n
    cdef int[::1] out=array('i',[0])*n
    cdef int[::1] group
    by_brand={}
    cached={}
    keys=[]
    for i,row in enumerate(rows):
        d=date_key(row)
        tags=brands(row) if d else ()
        keys.append(tags)
        if not tags: continue
        if d not in cached:
            try: cached[d]=datetime.fromisoformat(d).toordinal()
            except ValueError: cached[d]=-len(cached)-1
        days[i]=cached[d]
        for tag in tags:
            if tag not in by_brand: by_brand[tag]=array('i')
            by_brand[tag].append(i)
    for i in range(n):
        count=0
        for tag in keys[i]:
            group=by_brand[tag]
            m=len(group)
            count+=candidates(i,window,&days[0],&group[0],m,&seen[0],&out[count])
        if count:
            for j in sorted(out[:count]): yield i,j
