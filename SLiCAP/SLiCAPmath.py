#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
SLiCAP module with math functions.
"""
import numbers
import re
import sys
import subprocess
import sympy as sp
import numpy as np

np.seterr(all = 'ignore')

import SLiCAP.SLiCAPconfigure as ini
from numpy.polynomial import Polynomial
from numpy import trapezoid
from scipy.integrate import quad
from scipy.optimize import fsolve
from SLiCAP.SLiCAPlex import _replaceScaleFactors, _sympify, _SCALEFACTORS
from copy import deepcopy
from math import fsum

def det(M, method="ME"):
    """
    Returns the determinant of a square matrix 'M' calculated using recursive
    minor expansion (Laplace expansion).
    For large matrices with symbolic entries, this is faster than the built-in
    sympy.Matrix.det() method.

    :param M: Sympy matrix
    :type M: sympy.Matrix

    :param method: Method used:

                   - ME: SLiCAP Minor expansion
                   - MECPP: Minor expansion by the external C++/GiNaC engine
                     'slicap_det' (see SLiCAP_GiNAC.md). The command is
                     configured in the main configuration file [commands]; if it is not
                     available, det() falls back to 'ME' (same result,
                     computed in Python).
                   - BS: deprecated (removed); redirected to 'ME'
                   - LU: Sympy built-in LU method
                   - bareiss: Sympy built-in Bareis method

    :return: Determinant of 'M'
    :rtype:  sympy.Expr
    """
    M = float2rational(
        sp.Matrix(M))  # Have a Mutable Matrix with rational numbers
    factor = 1
    if M.shape[0] != M.shape[1]:
        print("ERROR: Cannot determine determinant of non-square matrix.")
        D = None
    if method == "BS":
        if not _mecpp_state["warned_bs"]:
            print("Warning: det(method='BS') is deprecated; using 'ME' instead.")
            _mecpp_state["warned_bs"] = True
        method = "ME"
    if method == "MECPP":
        D = _detMECPP(M)
        if D is not None:
            return D
        method = "ME"  # engine unavailable or failed; warning already printed
    if method == "ME" and ini.reduce_matrix and len(M.atoms(sp.Symbol)) > 0:
        M, factor = _eliminateVars(M, method)
    dim = M.shape[0]
    if M.is_zero_matrix:
        D = 0
    elif dim == 1:
        D = M[0, 0] * factor
    elif dim == 2:
        D = sp.expand(M[0, 0]*M[1, 1]-M[1, 0]*M[0, 1]) * factor
    elif method == "ME":
        D = _detME(M) * factor
    elif method == "LU":
        D = M.det(method="LU")
    elif method == "bareiss":
        D = M.det(method="bareiss")
    elif method == "laplace":
        D = M.det(method="laplace")
    else:
        print("ERROR: Unknown method for det(M).")
        D = None
    return D

def _eliminateVars(M, method):
    """
    Reduces the size of a matrix through division-free elimination of variables.
    Returns matrix with dim >= 1 and a multiplication factor for the determinant.

    :param M: sympy matrix
    :type M: sympy.Matrix()

    :return: (M, factor)
    
             - The returned matrix M is either a 1x1 matrix, a matrix of which 
               its entries are either zero or contain at least one symbol.
             - The returned factor is a nonzero (numeric) multiplication factor 
               for the determinant of the returned matrix to equal the 
               determinant of the original matrix.
               
    :rtype: tuple

    The returned factor 
    """
    factor = 1  # Scaling factor for determinant
    dim = M.shape[0]
    k, l = _find_numeric_entry(M)
    while k >= 0 and dim > 1:
        factor *= M[k, l]
        if (k+l) % 2:
            factor *= -1
        for i in range(dim):
            if M[i, l] != 0 and i != k:  # Test on zero increases speed
                for j in range(dim):
                    if M[k, j] != 0 and j != l:  # Test on zero increases speed
                        M[i, j] = sp.expand(M[i, j] - M[i, l]*M[k, j]/M[k, l])
        # remove row k and column l
        M = M.minor_submatrix(k, l)
        # reduce dimension
        dim -= 1
        k, l = _find_numeric_entry(M)
    return M, factor

def _find_numeric_entry(M):
    """
    Returns the (row, col) position of the first numeric entry in the matrix.

    :param M: sympy matrix
    :type M: sympy.Matrix()
    
    :return: (row, col)
    
             - row (int): row number of first numeric entry (-1 if not found)
             - col (int): column number of first numeric entry (-1 if not found)
    :rtype: tuple         
    """
    dim = M.shape[0]
    r, c = -1, -1
    for i in range(dim):
        for j in range(dim):
            if M[i, j] != 0 and M[i, j].is_number:
                return i, j
    return r, c

def _detME(M):
    dim = M.shape[0]
    if dim == 2:
        D = M[0, 0]*M[1, 1] - M[1, 0]*M[0, 1]
    else:
        D = 0
        for row in range(dim):
            if M[row, 0] != 0:
                minor = _detME(M.minor_submatrix(row, 0))
                if minor != 0:
                    if row % 2:
                        D += -M[row, 0] * minor
                    else:
                        D += M[row, 0] * minor
    return sp.expand(D)

# State for the external C++/GiNaC determinant engine (method 'MECPP') and
# one-time deprecation warnings; see SLiCAP_GiNAC.md.
_mecpp_state = {"checked": False, "ok": False, "warned_bs": False}

def _detMECPP(M):
    """
    Computes the determinant of 'M' with the external C++/GiNaC engine
    'slicap_det' (source: ginac_det/, see SLiCAP_GiNAC.md), using SLiCAP's
    own ME algorithm compiled with exact rational arithmetic.

    Returns the determinant as a sympy expression, or None when the engine
    is not configured, incompatible, or fails — det() then falls back to
    the Python 'ME' implementation, which remains the reference.

    An engine that is not installed falls back silently: 'MECPP' means
    "the fast engine when it is installed", and the main configuration
    knows whether it is (Anton, 2026-11-20, workshop: the warning at
    every run made users set 'ME' in every new project). A platform check
    at installation that writes 'ME' or 'MECPP' into the projects was
    considered and REJECTED: availability, not the platform, decides. An
    engine that is configured but incompatible still warns.

    :param M: Square sympy matrix with rational numeric entries
              (float2rational must have been applied).
    :type M: sympy.Matrix
    """
    cmd = ini.slicap_det
    if cmd == "":
        return None                         # not installed: 'ME', silently
    if not _mecpp_state["checked"]:
        _mecpp_state["checked"] = True
        try:
            r = subprocess.run([cmd, "--version"], capture_output=True,
                               text=True)
            _mecpp_state["ok"] = (r.returncode == 0 and
                                  r.stdout.startswith("slicap_det protocol 1"))
        except Exception:
            _mecpp_state["ok"] = False
        if not _mecpp_state["ok"]:
            print("Warning: '{}' is not a compatible slicap_det "
                  "(protocol 1); det(method='MECPP') falls back to "
                  "'ME'.".format(cmd))
    if not _mecpp_state["ok"]:
        return None
    # The wire format carries only alias names (sym0, sym1, ...): sympy
    # symbol names may be unlexable for GiNaC (e.g. the leading underscore
    # of a user symbol such as _x), and mapping the aliases back to
    # the ORIGINAL symbol objects preserves assumptions exactly.
    syms = sorted(M.free_symbols, key=lambda x: x.name)
    fwd = {s: sp.Symbol("sym{}".format(k)) for k, s in enumerate(syms)}
    rev = {a: s for s, a in fwd.items()}
    M = M.xreplace(fwd)
    dim = M.shape[0]
    lines = [str(dim)]
    for i in range(dim):
        for j in range(dim):
            lines.append(str(M[i, j]).replace("**", "^"))
    args = [cmd, "--method", "ME"]
    if not ini.reduce_matrix:
        args.append("--no-reduce")
    try:
        r = subprocess.run(args, input="\n".join(lines) + "\n",
                           capture_output=True, text=True)
    except Exception as e:
        print("Warning: slicap_det failed ({}); falling back to 'ME'.".format(e))
        return None
    if r.returncode != 0:
        msg = r.stderr.strip().splitlines()
        msg = msg[0] if msg else "no message"
        print("Warning: slicap_det returned an error ({}); falling back "
              "to 'ME'.".format(msg))
        return None
    try:
        D = _sympify(r.stdout.strip().replace("^", "**"),
                     locals={"Pi": sp.pi, "E": sp.E, "I": sp.I})
    except Exception:
        print("Warning: could not parse slicap_det output; falling back to 'ME'.")
        return None
    return D.xreplace({a: rev[a] for a in D.free_symbols if a in rev})

def _Roots(expr, var):
    if isinstance(expr, sp.Basic) and isinstance(var, sp.Symbol):
        params = expr.atoms(sp.Symbol)
        if var in params:
            if len(params) == 1:
                rts = _numRoots(expr, var)
            elif len(params) == 2 and sp.pi in params:
                rts = _numRoots(expr, var)
            else:
                rts = _symRoots(expr, var)
        else:
            rts = []
    else:
        rts = []
    return rts

def _symRoots(expr, var):
    expr = assumeRealParams(expr)
    polyExpr = sp.poly(expr, var)
    rootDict = sp.roots(polyExpr)
    rts = []
    for rt in rootDict.keys():
        for i in range(rootDict[rt]):
            rts.append(clearAssumptions(rt))
    return rts

def _numRoots(expr, var):
    """
    Returns the roots of the polynomial 'expr' with indeterminate 'var'.

    This function uses numpy for calculation of numeric roots.

    :note:

    See: https://docs.scipy.org/doc/numpy/reference/generated/numpy.polynomial.polynomial.polyroots.html

    :param expr: Univariate function.
    :type expr: sympy.Expr

    :param var: Indeterminate of 'expr'.
    :type var: sympy.Symbol
    """
    rts = []
    try:
        pol = sp.Poly(expr, var)
        coeffs = pol.all_coeffs()
        coeffs = [float(sp.N(coeffs[i]/sp.Poly.LC(pol))) for i in range(len(coeffs))]
    except sp.PolynomialError:
        print('ERROR: could not write expression as polynomial:\n\n')
        print('Try different setting for setting: ini.numer and/or ini.denom;')
        print('current settings: ', ini.numer, ini.denom, 'respectively.')
        coeffs = []
    coeffs = np.array(coeffs[::-1], dtype=float) # Reversed list to array
    try:
        p = Polynomial(coeffs)
        rts = np.flip(p.roots())
    except BaseException:
        exc_type, value, exc_traceback = sys.exc_info()
        print('\n', value)
        print("Error: cannot determine the roots of:", str(p))
    return rts

def coeffsTransfer(rational, var=ini.laplace, method='lowest'):
    """
    Returns a nested list with the coefficients of the variable of the
    numerator and of the denominator of 'rational'.

    The coefficients are in ascending order.

    :param rational: Rational function of the variable.
    :type rational: sympy.Expr

    :param variable: Variable of the rational function
    :type variable: sympy.Symbol

    :param method: Normalization method:

                   - "highest": the coefficients of the highest order of
                     <variable> of the denominator will be noramalized to unity.
                   - "lowest": the coefficients of the lowest order of
                     <variable> of the denominator will be noramalized to unity.

    :type method: str

    :return: Tuple with gain and two lists: [gain, numerCoeffs, denomCoeffs]

             #. gain (*sympy.Expr*): ratio of the nonzero coefficient of the
                lowest order of the numerator and the coefficient of the
                nonzero coefficient of the lowest order of the denominator.
             #. numerCoeffs  (*list*): List with all coeffcients of the
                numerator in ascending order.
             #. denomCoeffs  (*list*): List with all coeffcients of the
                denominator in ascending order.

    :rtype: tuple
    """
    if rational != 0:
        num, den = rational.as_numer_denom()
        try:
            numPoly = sp.Poly(num, var)
            denPoly = sp.Poly(den, var)
            if method == 'lowest':
                gainNum = sp.Poly.EC(numPoly)
                gainDen = sp.Poly.EC(denPoly)
            elif method == 'highest':
                gainNum = sp.Poly.LC(numPoly)
                gainDen = sp.Poly.LC(denPoly)
            numCoeffs = numPoly.all_coeffs()
            denCoeffs = denPoly.all_coeffs()
            gain = sp.simplify(gainNum/gainDen)
            numCoeffs = list(
                reversed([sp.simplify(numCoeffs[i]/gainNum) for i in range(len(numCoeffs))]))
            denCoeffs = list(
                reversed([sp.simplify(denCoeffs[i]/gainDen) for i in range(len(denCoeffs))]))
        except sp.PolynomialError:
            gain = sp.simplify(rational)
            numCoeffs = []
            denCoeffs = []
    else:
        gain = 0
        numCoeffs = [0]
        denCoeffs = [1]
    return (gain, numCoeffs, denCoeffs)

def normalizeRational(rational, var=ini.laplace, method='lowest'):
    """
    Normalizes a rational expression to:

    .. math::

        F(s) = gain\\,s^{\\ell}  \\frac{1+b_1s + ... + b_ms^m}{1+a_1s + ... + a_ns^n}

    :param Rational: Rational function of the variable.
    :type Rational: sympy.Expr

    :param var: Variable of the rational function
    :type var: sympy.Symbol

    :param method: Normalization method:

                   - "highest": the coefficients of the highest order of
                     <variable> of the denominator will be noramalized to unity.
                   - "lowest": the coefficients of the lowest order of
                     <variable> of the denominator will be noramalized to unity.

    :type method: str

    :return:  Normalized rational function of the variable; input that is
              not a rational function of 'var' (matrices, non-rational
              expressions) is returned unchanged — normalization is a
              presentation step and must pass anything else through.
    :rtype: sympy.Expr
    """
    try:
        gain, numCoeffs, denCoeffs = coeffsTransfer(
            rational, var=var, method=method)
    except (AttributeError, sp.PolynomialError, TypeError):
        return rational
    if len(numCoeffs) and len(denCoeffs):
        numCoeffs = list(reversed(numCoeffs))
        denCoeffs = list(reversed(denCoeffs))
        num = sp.Poly(numCoeffs, var).as_expr()
        den = sp.Poly(denCoeffs, var).as_expr()
        rational = gain*num/den
    return rational

def _cancelPZ(poles, zeros):
    """
    Cancels poles and zeros that coincide within the displayed accuracy.

    :note:

    The display accuracy (number of digits) is defined by ini.disp.

    :param poles: List with poles (*float*) of a Laplace rational function.
    :type poles: list

    :param zeros: List with zeros (*float*) of a Laplace rational function.
    :type zeros: list

    :return: Tuple with a list with poles (*float*) and a list with zeros (*float*).
    :rtype: Tuple with two lists,
    """
    newPoles = []
    newZeros = []
    # make a copy of the lists of poles and zeros, this one will be modified
    newPoles = [poles[i] for i in range(len(poles))]
    newZeros = [zeros[i] for i in range(len(zeros))]
    for j in range(len(zeros)):
        for i in range(len(poles)):
            cancel = False
            # Check if zero coincides with pole
            diff = poles[i]-zeros[j]
            if not diff:
                cancel = True
            else:
                try:
                    syms = len(list(diff.atoms(sp.Symbol)))
                except:
                    syms = 0
                if not syms:
                    ssum = poles[i]+zeros[j]
                    erel = abs(0.5*diff/ssum)
                    if erel < 10**(-ini.disp):
                        cancel = True
                    else:
                        cancel = False
                else:
                    cancel = False
            if cancel:
                # if the pole and the zero exist in newPoles and newZeros, respectively
                # then remove the pair
                if poles[i] in newPoles and zeros[j] in newZeros:
                    newPoles.remove(poles[i])
                    newZeros.remove(zeros[j])
    return (newPoles, newZeros)

def _zeroValue(numer, denom, var):
    """
    Returns the zero frequency (s=0) value of numer/denom.

    :param numer: Numerator of a rational function of the Laplace variable
    :type numer:  sympy.Expr

    :param denom: Denominator of a rational function of the Laplace variable
    :type denom:  sympy.Expr

    :return:      zero frequency (s=0) value of numer/denom.
    :rtype:       sympy.Expr
    """
    # numer = sp.simplify(numer)
    # denom = sp.simplify(denom)
    numerValue = numer.xreplace({var: 0})
    denomValue = denom.xreplace({var: 0})
    if numerValue == 0 and denomValue == 0:
        try:
            gain = sp.limit(numer/denom, var, 0)
        except:
            gain = sp.Symbol("undefined")
    elif numerValue == 0:
        gain = sp.N(0)
    elif denomValue == 0:
        gain = sp.oo
    else:
        gain = sp.simplify(numerValue/denomValue)
    return gain

def findServoBandwidth(loopgainRational):
    """
    Determines the intersection points of the asymptotes of the magnitude of
    the loopgain with unity.

    :param loopgainRational: Rational function of the Laplace variable, that
           represents the loop gain of a circuit.
    :type LoopgainRational: sympy.Expr

    :return: Dictionary with key-value pairs:

             - hpf: frequency of high-pass intersection
             - hpo: order at high-pass intersection
             - lpf: frequency of low-pass intersection
             - lpo: order at low-pass intersection
             - mbv: mid-band value of the loopgain (highest value at order = zero)
             - mbf: lowest freqency of mbv

             or None, with a warning, if the loop gain is not a ratio of
             polynomials in the Laplace variable, e.g. with a delay
             exp(-s*T).
    :rtype: dict, NoneType
    """
    # A loop gain that is not rational WAS passed on to _numRoots(), which
    # failed with an UnboundLocalError. FIXED (Anton, 2026-11-24): a warning
    # and None, so that a script continues. A ValueError was built on
    # 2026-11-23 and REPLACED (Anton, 2026-11-24: an exception stops the
    # script). Support of delays by a rational (Pade) approximation was
    # considered and REJECTED as a bug fix (2026-11-23): it is a new feature.
    if not loopgainRational.is_rational_function(ini.laplace):
        print("Warning: findServoBandwidth: the loop gain is not a ratio of "
              "polynomials in {0}, e.g. it has a delay exp(-{0}*T)."
              .format(ini.laplace))
        return None
    numer, denom = loopgainRational.as_numer_denom()
    poles = _numRoots(denom, ini.laplace)
    zeros = _numRoots(numer, ini.laplace)
    poles, zeros = _cancelPZ(poles, zeros)
    numPoles = len(poles)
    numZeros = len(zeros)
    numCornerFreqs = numPoles + numZeros
    gain, coeffsN, coeffsD = coeffsTransfer(loopgainRational)
    # A loop gain without poles or zeros (e.g. resistive feedback around a
    # frequency-independent controller) has a mid-band value and nothing
    # else; the loop below never runs, so define the result here instead of
    # failing with an unbound 'result' (2026-09-11).
    result = {'mbv': np.abs(float(gain)), 'mbf': 0.0, 'lpf': None, 'lpo': None,
              'hpf': None, 'hpo': None}
    freqsOrders = np.zeros((numCornerFreqs, 2), dtype='float64')
    for i in range(numZeros):
        freqsOrders[i, 0] = np.abs(zeros[i])
        freqsOrders[i, 1] = 1
    for i in range(numPoles):
        freqsOrders[numZeros + i, 0] = np.abs(poles[i])
        freqsOrders[numZeros + i, 1] = -1
    # sort the rows with increasing corner frequencies
    freqsOrders = freqsOrders[freqsOrders[:, 0].argsort()]
    for i in range(numCornerFreqs):
        if i == 0:
            # Initialize variables
            value = np.abs(float(gain))
            fcorner = float(freqsOrders[i, 0])
            order = int(freqsOrders[i, 1])
            result = _initServoResults(fcorner, order, value)
        elif freqsOrders[i, 0] == 0:
            # Update corner frequency and order
            fcorner = float(freqsOrders[i, 0])
            order += int(freqsOrders[i, 1])
        else:
            new_fcorner = float(freqsOrders[i, 0])
            new_order = int(order + freqsOrders[i, 1])
            # Determine new value at corner frequency
            if order == 0:
                new_value = value
            elif fcorner == 0:  # first pole or zero in origin
                new_value = value * new_fcorner ** order
            else:
                new_value = value * (new_fcorner / fcorner) ** order
            # Determine unity-gain frequencies
            if new_value > 1 and new_order < 0:
                # low-pass intersection
                result['lpf'] = new_fcorner * new_value ** (-1/new_order)
                result['lpo'] = new_order
            elif new_value < 1 and new_order > 0:
                # high-pass intersection
                result['hpf'] = new_fcorner * new_value ** (-1/new_order)
                result['hpo'] = new_order
            if new_value > 1 and (result['mbv'] == None or new_value > result['mbv']):
                # A new or larger midband value
                result['mbv'] = new_value
                result['mbf'] = new_fcorner
            # Update value, corner frequency, and order
            value = new_value
            order = new_order
            fcorner = new_fcorner
    for key in result.keys():
        try:
            result[key] = float(result[key])
        except TypeError:
            pass
    if ini.hz:
        if result['hpf'] != None:
            result['hpf'] = result['hpf']/np.pi/2
        if result['lpf'] != None:
            result['lpf'] = result['lpf']/np.pi/2
        if result['mbf'] != None:
            result['mbf'] = result['mbf']/np.pi/2
    return result

def _initServoResults(fcorner, order, value):
    result = {}
    result['mbv'] = None
    result['mbf'] = None
    result['lpf'] = None
    result['lpo'] = None
    result['hpf'] = None
    result['hpo'] = None
    if fcorner == 0:
        if order < 0:
            result['mbv'] = sp.oo
            result['mbf'] = 0
            result['lpf'] = value**(-1/order)
            result['lpo'] = order
        elif order > 0:
            result['hpf'] = value**(-1/order)
            result['hpo'] = order
    elif value > 1 and order < 0:
        result['mbv'] = value
        result['mbf'] = 0
        result['lpf'] = fcorner * value**(-1/order)
        result['lpo'] = order
    elif value < 1 and order > 0:
        result['hpf'] = fcorner * value**(-1/order)
        result['hpo'] = order
    return result

def _checkNumber(var, parDefs=None):
    """
    Returns a number with its value represented by var, or None.

    With *parDefs* a var that names a parameter with a numeric value in
    them is resolved to that value (fullSubs). A simulation setting - a
    stepping limit, a sweep limit - then follows the specs like a
    component value does (Anton, 2026-11-09).

    :param var: Variable that may represent a number, or the name of a
                parameter of *parDefs*.
    :type var: str, sympy object, int, float

    :param parDefs: parameter definitions, as circuit.parDefs; None resolves
                    nothing.
    :type parDefs: dict, NoneType

    :return: Rational number
    :rtype: sympy.rational
    """
    text = _replaceScaleFactors(var) if type(var) == str else str(var)
    try:
        return sp.Rational(text)
    except BaseException:
        pass
    if parDefs and str(var).strip().isidentifier():
        symbol = sp.Symbol(str(var).strip())
        if symbol in parDefs:
            value = sp.N(fullSubs(parDefs[symbol], parDefs))
            if value.is_number and value.is_real:
                return sp.Rational(str(float(value)))
    return None

def str2number(var):
    """
    Returns a number with its value represented by var.

    :param var: Variable that may represent a number.
    :type var: str, sympy object, int, float

    :return: number
    :rtype: float, int
    """
    return eval(_replaceScaleFactors(str(var)))

def _checkNumeric(exprList):
    """
    Returns True is all entries in the list 'exprList' are numeric.

    :param exprList; List with numbers and/or expressions
    :type exprList: list

    :return: True is all entries in 'exprList' are numeric.
    :rtype: Bool
    """
    numeric = True
    for item in exprList:
        try:
            complex(item)
        except:
            item = item.evalf()
            params = item.atoms(sp.Symbol)
            if len(params) > 0:
                numeric = False
                break
    return numeric

def _checkExpression(expr):
    """
    Returns the sympy expression of expr.

    :param expr: argument that may represent a number or an expression.
    :type expr: str, sympy object, int, float

    :return: sympy expression
    :rtype: int, float
    """
    sym_in = []
    if type(expr) == str:
        try:
            sym_in = _sympify(expr).atoms(sp.Symbol)
        except sp.SympifyError:
            pass
        out = _replaceScaleFactors(expr)
    else:
        out = str(expr)
    try:
        out = _sympify(out, rational=True)
        sym_out = out.atoms(sp.Symbol)
        for item in sym_in:
            if item not in sym_out:
                print("Error in symbol name: %s."%(item))
    except sp.SympifyError:
        exc_type, value, exc_traceback = sys.exc_info()
        print('\n', value)
        print("Error in expression:", expr)
        out = None
    return out

def fullSubs(valExpr, parDefs):
    """
    Returns 'valExpr' after all parameters of 'parDefs' have been substituted
    into it recursively until no changes occur, or until the maximum number of
    substitutions is achieved.

    The maximum number opf recursive substitutions is set by ini.maxRexSubst.

    :param valExpr: Eympy expression in which the parameters should be substituted.
    :type valExpr: sympy.Expr, sympy.Symbol, int, float

    :param parDefs: Dictionary with key-value pairs:

                    - key (*sympy.Symbol*): parameter name
                    - value (*sympy object, int, float*): value of the parameter

    :return: Expression or value obtained from recursive substitutions of
             parameter definitions into 'valExpr'.
    :rtype: sympy object, int, float
    """
    strValExpr = str(valExpr)
    i = 0
    newvalExpr = 0
    while valExpr != newvalExpr and i < ini.max_rec_subst and isinstance(valExpr, sp.Basic):
        # create a substitution dictionary with the smallest number of entries (this speeds up the substitution)
        substDict = {}
        params = valExpr.atoms(sp.Symbol)
        for param in params:
            if param in parDefs.keys():
                # Every value takes the string round-trip below (a former
                # sympy-value fast path compared a type against a bool and
                # was dead; removed 2026-07-13, behavior unchanged).
                symval = _sympify(str(parDefs[param]), rational=True)
                if isinstance(symval, sp.Rational) and not isinstance(symval, sp.Integer):
                    # Non-integer rational (e.g. Rational(7293,10000)): use
                    # Float to prevent rational-power lockup in sp.N().
                    # Integers, pi, E, sqrt(2) are all left untouched.
                    substDict[param] = sp.Float(symval, 15)
                else:
                    substDict[param] = symval
        # perform the substitution
        newvalExpr = valExpr
        valExpr = newvalExpr.xreplace(substDict)
        i += 1
    if i == ini.max_rec_subst:
        print("Warning: reached maximum number of substitutions for expression '{0}'".format(
            strValExpr))
    return float2rational(valExpr)

def assumeRealParams(expr, params='all'):
    """
    Returns the sympy expression 'expr' in which variables, except the
    Laplace variable, have been redefined as real.

    :param expr: Sympy expression
    :type expr: sympy.Expr, sympy.Symbol

    :param params: List with variable names (*str*), or 'all' or a variable name (*str*).
    :type params: list, str

    :return: Expression with redefined variables.
    :rtype: sympy.Expr, sympy.Symbol
    """
    if type(params) == list:
        for i in range(len(params)):
            expr = expr.xreplace(
                {sp.Symbol(params[i]): sp.Symbol(params[i], real=True)})
    elif type(params) == str:
        if params == 'all':
            params = expr.atoms(sp.Symbol)
            for param in params:
                if param != ini.laplace:
                    expr = expr.xreplace(
                        {sp.Symbol(str(param)): sp.Symbol(str(param), real=True)})
        else:
            expr = expr.xreplace(
                {sp.Symbol(params): sp.Symbol(params, real=True)})
    else:
        print("Error: expected type 'str' or 'lst', got '{0}'.".format(
            type(params)))
    return expr

def assumePosParams(expr, params='all'):
    """
    Returns the sympy expression 'expr' in which  variables, except the
    Laplace variable, have been redefined as positive.

    :param expr: Sympy expression
    :type expr: sympy.Expr, sympy.Symbol

    :param params: List with variable names (*str*), or 'all' or a variable name (*str*).
    :type params: list, str

    :return: Expression with redefined variables.
    :rtype: sympy.Expr, sympy.Symbol
    """
    if type(params) == list:
        for i in range(len(params)):
            if params[i] == 't':
                expr = expr.replace(sp.Heaviside(sp.Symbol('t')), 1)
            expr = expr.xreplace(
                {sp.Symbol(params[i]): sp.Symbol(params[i], positive=True)})
    elif type(params) == str:
        if params == 'all':
            params = list(expr.atoms(sp.Symbol))
            for param in params:
                if param != ini.laplace and param != ini.frequency:
                    if param == sp.Symbol('t'):
                        expr = expr.replace(sp.Heaviside(sp.Symbol('t')), 1)
                    expr = expr.xreplace(
                        {param: sp.Symbol(str(param), positive=True)})
        elif params == 't':
                expr = expr.replace(sp.Heaviside(sp.Symbol('t')), 1)
        else:
            expr = expr.xreplace(
                {sp.Symbol(params): sp.Symbol(params, positive=True)})
    else:
        print("Error: expected type 'str' or 'lst', got '{0}'.".format(
            type(params)))
    return expr

def clearAssumptions(expr, params='all'):
    """
    Returns the sympy expression 'expr' in which  the assumtions 'Real' and
    'Positive' have been deleted.

    :param expr: Sympy expression
    :type expr: sympy.Expr, sympy.Symbol

    :param params: List with variable names (*str*), or 'all' or a variable name (*str*).
    :type params: list, str

    :return: Expression with redefined variables.
    :rtype: sympy.Expr, sympy.Symbol
    """
    if type(params) == list:
        for i in range(len(params)):
            expr = expr.xreplace(
                {sp.Symbol(params[i], positive=True): sp.Symbol(params[i])})
            expr = expr.xreplace(
                {sp.Symbol(params[i], real=True): sp.Symbol(params[i])})
    elif type(params) == str:
        if params == 'all':
            params = sp.N(expr).atoms(sp.Symbol)
            try:
                params.remove(ini.laplace)
            except BaseException:
                pass
            for param in params:
                expr = expr.xreplace(
                    {sp.Symbol(str(param), positive=True): sp.Symbol(str(param))})
                expr = expr.xreplace(
                    {sp.Symbol(str(param), real=True): sp.Symbol(str(param))})
        else:
            expr = expr.xreplace(
                {sp.Symbol(params, positive=True): sp.Symbol(params)})
            expr = expr.xreplace(
                {sp.Symbol(params, real=True): sp.Symbol(params)})
    else:
        print("Error: expected type 'str' or 'lst', got '{0}'.".format(
            type(params)))
    return expr

def phaseMargin(LaplaceExpr):
    """
    Calculates the phase margin assuming a loop gain definition according to
    the asymptotic gain model.

    This function uses **scipy.optimize.fsolve()** with its default
    tolerance (xtol = 1.5e-8) for determination of the unity-gain frequency.
    It solves ``|L| - 1 = 0`` on the numeric coefficients of the loop gain
    L. It uses the function **SLiCAPmath.findServoBandwidth()** for the
    initial guess.

    The phase margin and the unity-gain frequency are None when the
    asymptotes of ``|L|`` do not cross unity (no initial guess), and when
    the solver does not converge to ``|L| = 1`` from that guess. The latter
    happens when ``|L|`` does not cross unity, and for some loop gains with a
    resonance or dip near the crossing. They are also None for a loop gain
    that is not a ratio of polynomials in the Laplace variable, e.g. with a
    delay exp(-s*T). Then a warning is printed and the script continues. For
    a list, the warning gives the list index of the loop gain, and the list
    holds None at that index.

    if ini.hz == True, the units will be degrees and Hz, else radians and
    radians per seconds.

    :param LaplaceExpr: Univariate function (sympy.Expr*) or list with
                        univariate functions (sympy.Expr*) of the Laplace
                        variable.
    :type LaplaceExpr: sympy.Expr, list

    :return: Tuple with phase margin (*float*) and unity-gain frequency
             (*float*), or Tuple with lists with phase margins (*float*) and
             unity-gain frequencies (*float*).

    :rtype: tuple
    """
    # The solver WAS run on the lambdified sympy expression Abs(L) - 1.
    # REPLACED (Anton, 2026-11-22) by the numeric coefficients: building and
    # lambdifying that expression took 55-65 % of the time. The numeric
    # route is about 3x faster on the book examples. Its rounding differs,
    # so the solver stops at a slightly different point. On 365 test loop
    # gains, results moved by up to 1.6e-14 relative. The limit is the
    # solver tolerance, not float rounding. Where |L| crosses unity with a
    # very small slope, f_u moved by up to 1.1e-8 relative and the margin by
    # up to 5.5e-7 deg. Neither result is closer to the true root.
    # Lambdify of L with abs taken in numpy was considered and REJECTED
    # (2026-11-22): it keeps the lambdify cost, and Abs.eval moves known
    # factors out of the abs, so its rounding differs as well.
    #
    # The solver result WAS used without a convergence check. FIXED (Anton,
    # 2026-11-22): a run that did not converge returned meaningless values,
    # even negative frequencies. Now such a run gives None. This covers a
    # loop gain whose magnitude does not cross unity. It also covers a
    # resonance or dip near the crossing that misleads the solver from the
    # asymptotic guess. The no-crossover case WAS found by catching (except
    # BaseException) the error of fsolve on a None guess. REPLACED
    # (2026-11-22) by the explicit checks below.
    #
    # |L(j w)| is even in w, so -f_u is a root as well. fsolve can converge
    # to it when the guess lies far above f_u, e.g. for -1.02**3/(1 + s/w0)**3.
    # f_u and the margin WERE then returned with the wrong sign. FIXED
    # (Anton, 2026-11-23): the root found is replaced by its absolute value.
    #
    # The residual limit: a crossover found to the solver's xtol of 1.5e-8
    # leaves | |L| - 1 | below 1e-6 for slopes up to 60 (1200 dB/decade).
    # Measured (2026-11-22) on about 1900 loop gains: converged residuals
    # up to 2.3e-12, failed runs down to 0.03.
    #
    # The message WAS "Error: ...". REPLACED (Anton, 2026-11-24) by
    # "Warning: ...": the script continues, as it does for a loop gain that
    # is not rational.
    maxResidual = 1e-6
    freqs = []
    mrgns = []
    isList = type(LaplaceExpr) == list
    if not isList:
        LaplaceExpr = [LaplaceExpr]
    for i, expr in enumerate(LaplaceExpr):
        #expr = normalizeRational(sp.N(expr))
        expr = sp.N(expr)
        servo = findServoBandwidth(expr)
        guess = None if servo is None else servo['lpf']
        coeffs = None if servo is None else _rational_coeffs_numeric(expr, ini.laplace)
        freq = None
        mrgn = None
        if guess is not None and coeffs is not None:
            func = lambda f: np.abs(_coeffs_response(coeffs, f)) - 1
            x, info, ier, _ = fsolve(func, guess, full_output=True)
            if ier == 1 and abs(info['fvec'][0]) < maxResidual:
                freq = abs(float(x[0]))
                mrgn = float(_phaseFunc_f(expr, freq))
        if freq is None:
            where = " (list index {0})".format(i) if isList else ""
            print("Warning: could not determine unity-gain frequency for "
                  "phase margin{0}.".format(where))
        freqs.append(freq)
        mrgns.append(mrgn)
    if len(freqs) == 1:
        mrgns = mrgns[0]
        freqs = freqs[0]
    return (mrgns, freqs)

def sampleExpr(expr, var="x", start=0, stop=1, num=200, log=False):
    """
    Samples an expression in one variable: returns the x and y arrays of
    y = expr(x) over the range, linearly or logarithmically spaced. The
    numeric data of a function sketch on a schematic (the Draw menu's
    "Function curve") and of a trace made from an expression.

    :param expr: Expression in *var*, in SLiCAP notation (``"exp(x) - 1"``,
                 scale factors allowed), or a sympy expression.
    :type expr: str, sympy.Expr

    :param var: The variable of the expression.
    :type var: str

    :param start: Start of the range of *var* (SLiCAP notation allowed).
    :type start: str, int, float

    :param stop: End of the range.
    :type stop: str, int, float

    :param num: Number of samples.
    :type num: int

    :param log: True spaces the samples logarithmically (start and stop
                must be positive).
    :type log: bool

    :return: (x, y) as numpy arrays; points where the expression is not
             finite are left out.
    :rtype: tuple

    :Example:

    >>> x, y = sl.sampleExpr("exp(x) - 1", "x", 0, 3, 100)
    """
    if isinstance(expr, str):
        expr = _checkExpression(expr)
    if expr is None:
        raise ValueError("sampleExpr: the expression is not valid SLiCAP notation.")
    x0, x1 = float(_checkNumber(start)), float(_checkNumber(stop))
    num = max(2, int(num))
    if log:
        if x0 <= 0 or x1 <= 0:
            raise ValueError("sampleExpr: a logarithmic range needs positive limits.")
        x = np.logspace(np.log10(x0), np.log10(x1), num)
    else:
        x = np.linspace(x0, x1, num)
    xVar = sp.Symbol(str(var))
    y = np.array([complex(v).real if np.isfinite(complex(v)) else np.nan
                  for v in _makeNumData(sp.sympify(expr), xVar, x)], dtype=float)
    keep = np.isfinite(y)
    return x[keep], y[keep]


def _makeNumData(yFunc, xVar, x, normalize=False):
    """
    Returns a list of values y, where y[i] = yFunc(x[i]).

    :param yFunc: Function
    :type yFunc: sympy.Expr

    :param xVar: Variable that needs to be substituted in *yFunc*
    :type xVar: sympy.Symbol

    :param x: List with values of x
    :type x: list

    :param normalize: True if rational function needs to be normalized. Defaults to True.
    :type normalize: Bool

    :return: list with y values: y[i] = yFunc(x[i]).
    :rtype:  list
    """
    if normalize:
        yFunc = normalizeRational(sp.N(yFunc), xVar)
    else:
        yFunc = sp.N(yFunc)
    if xVar in yFunc.atoms(sp.Symbol):
        if yFunc.has(sp.Heaviside):
            y = _evalHeavisideTerms(yFunc, xVar, np.asarray(x, dtype=float))
        else:
            # lambdify; the point-by-point substitution is the FALLBACK
            # only: on the manual's periodic pulse response it cost 41 s
            # against 0.02 s (Anton, 2026-09-21: "plots.py locks up").
            try:
                func = sp.lambdify(xVar, yFunc, ini.lambdify)
                y = func(x)
            except Exception:
                y = [sp.N(yFunc.xreplace({xVar: x[i]})).doit() for i in range(len(x))]
    else:
        y = [sp.N(yFunc) for i in range(len(x))]
    return y

def _evalHeavisideTerms(yFunc, xVar, x):
    """
    Evaluates a sum of terms f_i(x) * Heaviside(x - x_i) the way a designer
    reads it (Anton, 2026-09-21): first the Heaviside, and the factor f_i
    only where it is switched on. A time-domain response after the inverse
    Laplace transform (step2PeriodicPulse, delayed responses) is such a sum;
    the naive product evaluated f_i everywhere, and where the Heaviside is 0
    the growing exponential of f_i overflowed to inf, 0 * inf = nan, and the
    plot broke off. Terms without a Heaviside, or with one that is not a
    step at a point, are evaluated as they are.

    :param yFunc: expression in xVar (numeric coefficients)
    :type yFunc: sympy.Expr
    :param xVar: the variable
    :type xVar: sympy.Symbol
    :param x: the sample points
    :type x: numpy.ndarray
    :return: y values (complex if the expression is)
    :rtype: numpy.ndarray
    """
    # step2PeriodicPulse writes every delay as UnevaluatedExpr(t - t_d): the
    # wrapping keeps SymPy from splitting exp(-a*(t - t_d)) into
    # exp(a*t_d)*exp(-a*t), which overflows. The expression is unwrapped
    # HERE, where it is evaluated after its switch only. Inside the wrapping
    # the slope of a step argument read as Derivative(t - t_d, t), not as a
    # number, so every delayed term was evaluated at all times: before its
    # switch exp(a*(t_d - t)) overflowed once a*t_d > 709, and 0*inf = nan
    # (2026-11-21: 20 pulses of a 22.5k rad/s pole gave 373 nan of 2000
    # samples). Removing the wrapping from step2PeriodicPulse was considered
    # and REJECTED (Anton, 2026-11-21): it is right for the expression, the
    # evaluator must read it.
    yFunc = yFunc.replace(lambda e: isinstance(e, sp.UnevaluatedExpr),
                          lambda e: e.args[0])
    y = np.zeros(len(x), dtype=complex)
    for term in sp.Add.make_args(yFunc):
        steps = [h for h in term.atoms(sp.Heaviside) if h.args[0].has(xVar)]
        a = b = None
        if len(steps) == 1:
            arg = steps[0].args[0]
            a, b = sp.diff(arg, xVar), arg.xreplace({xVar: sp.Integer(0)})
            if not (a.is_number and b.is_number and a != 0):
                a = b = None                             # not a*x + b
        if a is not None:
            h = steps[0]
            x0 = float(-b / a)
            h0 = float(h.args[1]) if len(h.args) > 1 else 0.5
            rising = float(a) > 0
            at = np.isclose(x, x0, rtol=0.0, atol=1e-12 * max(1.0, abs(x0)))
            on = ((x > x0) if rising else (x < x0)) & ~at
            rest = term.xreplace({h: sp.Integer(1)})
            # Evaluate the switched factor in the time SINCE the switch,
            # u = x - x0 >= 0: sympy had written exp(-a*(x - x0)) as the
            # number exp(a*x0) times exp(-a*x), and that number overflows
            # in numpy for a large delay. With x = x0 + u the number is
            # multiplied back out exactly and every exponential decays.
            rest = sp.expand(rest.xreplace({xVar: xVar + x0}), power_exp=True)
            f = sp.lambdify(xVar, rest, ini.lambdify)
            if np.any(on):
                y[on] += np.asarray(f(x[on] - x0), dtype=complex)
            if np.any(at) and h0 != 0:
                y[at] += h0 * np.asarray(f(x[at] - x0), dtype=complex)
        else:
            try:
                f = sp.lambdify(xVar, term, ini.lambdify)
                y += np.asarray(f(x), dtype=complex) * np.ones(len(x))
            except Exception:
                y += np.array([complex(sp.N(term.xreplace({xVar: xi})).doit()) for xi in x])
    if np.all(np.imag(y) == 0):
        y = np.real(y)
    return y


def _rational_coeffs_numeric(expr, var):
    """
    Returns (numCoeffs, denCoeffs) as complex lists for a univariate rational
    function of 'var' with numeric coefficients, both scaled by their common
    largest coefficient magnitude so the float conversion cannot overflow
    (the scale cancels in num/den). Returns None when 'expr' is not such a
    function; callers then use their symbolic path.

    :param expr: Function of 'var'.
    :type expr: sympy.Expr

    :param var: Variable of 'expr'
    :type var: sympy.Symbol

    :return: (numCoeffs, denCoeffs) in decreasing order of the exponent of
             'var', or None.
    :rtype: tuple, NoneType
    """
    if not isinstance(expr, sp.Basic):
        return None
    if getattr(expr, "is_Matrix", False):
        return None
    if expr.free_symbols - {var}:
        return None
    num, den = expr.as_numer_denom()
    try:
        npoly = sp.Poly(num, var)
        dpoly = sp.Poly(den, var)
    except sp.PolynomialError:
        return None
    ncoeffs = npoly.all_coeffs()
    dcoeffs = dpoly.all_coeffs()
    try:
        scale = max(sp.Abs(c) for c in ncoeffs + dcoeffs)
        if scale == 0:
            return [0.0], [1.0]
        ncoeffs = [complex(c / scale) for c in ncoeffs]
        dcoeffs = [complex(c / scale) for c in dcoeffs]
    except (TypeError, ValueError):
        return None
    return ncoeffs, dcoeffs

def _freq_response(LaplaceExpr, f):
    """
    Numeric complex frequency response of 'LaplaceExpr': the Laplace
    variable is replaced with 2*pi*1j*f (ini.hz == True) or 1j*f
    (ini.hz == False) and the rational function is evaluated with numpy
    on its scaled float coefficients — no symbolic evaluation.

    Returns None when 'LaplaceExpr' is not a univariate rational function
    of the Laplace variable with numeric coefficients; callers then fall
    back to their symbolic path.

    :param LaplaceExpr: Univariate function of the Laplace variable.
    :type LaplaceExpr: sympy.Expr

    :param f: Frequency value, list or array of frequency values.

    :return: Complex response array (shape of f), or None.
    :rtype: numpy.ndarray, NoneType
    """
    coeffs = _rational_coeffs_numeric(LaplaceExpr, ini.laplace)
    if coeffs is None:
        return None
    return _coeffs_response(coeffs, f)

def _coeffs_response(coeffs, f):
    """
    Numeric complex frequency response of the rational function with the
    coefficients 'coeffs' = (numCoeffs, denCoeffs) from
    _rational_coeffs_numeric(). The Laplace variable is replaced with
    2*pi*1j*f (ini.hz == True) or 1j*f (ini.hz == False).

    This is the evaluation part of _freq_response(). A caller that
    evaluates one function many times, such as the solver in
    phaseMargin(), extracts the coefficients once and calls this.

    :param coeffs: (numCoeffs, denCoeffs) in decreasing order of the
                   exponent of the Laplace variable.
    :type coeffs: tuple

    :param f: Frequency value, list or array of frequency values.

    :return: Complex response array (shape of f).
    :rtype: numpy.ndarray
    """
    ncoeffs, dcoeffs = coeffs
    w = np.asarray(f, dtype=float)
    jw = 2j * np.pi * w if ini.hz else 1j * w
    with np.errstate(divide='ignore', invalid='ignore', over='ignore'):
        return np.polyval(ncoeffs, jw) / np.polyval(dcoeffs, jw)

def _magFunc_f(LaplaceExpr, f):
    """
    Calculates the magnitude at the real frequency f (Fourier) from the
    univariate function 'LaplaceExpr' of the Laplace variable.

    If ini.hz == true, the Laplace variable will be replaced with
    2*sp.pi*sp.I*ini.frequency.

    If ini.hz == False, the Laplace variable will be replaced with
    sp.I*ini.frequency.

    :param LaplaceExpr: Univariate function of the Laplace variable.
    :type LaplaceExpr: sympy.Expr

    :param f: Frequency value (*float*), or a numpy array with frequency values
              (*float*).

    :return: Magnitude at the specified frequency, or list with magnitudes at
             the specified frequencies.

    :rtype: float, numpy.array
    """
    H = _freq_response(LaplaceExpr, f)
    if H is not None:
        return np.abs(H)
    #LaplaceExpr = normalizeRational(sp.N(LaplaceExpr))
    LaplaceExpr = sp.N(LaplaceExpr)
    if type(f) == list:
        # Convert lists into numpy arrays
        f = np.array(f)
    # Obtain the Fourier transform from the Laplace transform
    if ini.hz == True:
        data = LaplaceExpr.xreplace({ini.laplace: 2*sp.pi*sp.I*ini.frequency})
    else:
        data = LaplaceExpr.xreplace({ini.laplace: sp.I*ini.frequency})
    result = _makeNumData(sp.Abs(data), ini.frequency, f, normalize=False)
    return result

def _dB_magFunc_f(LaplaceExpr, f):
    """
    Calculates the dB magnitude at the real frequency f (Fourier) from the
    univariate function 'LaplaceExpr' of the Laplace variable.

    If ini.hz == true, the Laplace variable will be replaced with
    2*sp.pi*sp.I*ini.frequency.

    If ini.hz == False, the Laplace variable will be replaced with
    sp.I*ini.frequency.

    :param LaplaceExpr: Univariate function of the Laplace variable.
    :type LaplaceExpr: sympy.Expr

    :param f: Frequency value (*float*), or a numpy array with frequency values
              (*float*).

    :return: dB Magnitude at the specified frequency, or list with dB magnitudes
             at the specified frequencies.

    :rtype: float, numpy.array
    """
    H = _freq_response(LaplaceExpr, f)
    if H is not None:
        with np.errstate(divide='ignore', invalid='ignore'):
            return 20 * np.log10(np.abs(H))
    #LaplaceExpr = normalizeRational(sp.N(LaplaceExpr))
    LaplaceExpr = sp.N(LaplaceExpr)
    if type(f) == list:
        f = np.array(f)
    if ini.hz == True:
        data = LaplaceExpr.xreplace({ini.laplace: 2*sp.pi*sp.I*ini.frequency})
    else:
        data = LaplaceExpr.xreplace({ini.laplace: sp.I*ini.frequency})
    result = _makeNumData(20*sp.log(sp.Abs(sp.N(data)), 10),
                          ini.frequency, f, normalize=False)
    return result

def _phaseFunc_f(LaplaceExpr, f):
    """
    Calculates the phase angle at the real frequency f (Fourier) from the
    univariate function 'LaplaceExpr' of the Laplace variable.

    If ini.hz == true, the Laplace variable will be replaced with
    2*sp.pi*sp.I*ini.frequency.

    If ini.hz == False, the Laplace variable will be replaced with
    sp.I*ini.frequency.

    :param LaplaceExpr: Univariate function of the Laplace variable.
    :type LaplaceExpr: sympy.Expr

    :param f: Frequency value (*float*), or a numpy array with frequency values
              (*float*).

    :return: Angle at the specified frequency, or list with angles at
             the specified frequencies.

    :rtype: float, numpy.array
    """
    H = _freq_response(LaplaceExpr, f)
    if H is not None:
        phase = np.asarray(np.angle(H))
        if phase.ndim:            # unwrap needs a sweep; a scalar f
            phase = np.unwrap(phase)  # (phaseMargin) is returned as-is
        if ini.hz:
            phase = phase * 180 / np.pi
        return phase
    #LaplaceExpr = normalizeRational(sp.N(LaplaceExpr))
    LaplaceExpr = sp.N(LaplaceExpr)
    if type(f) == list:
        f = np.array(f)
    if ini.hz == True:
        data = LaplaceExpr.xreplace({ini.laplace: 2*sp.pi*sp.I*ini.frequency})
    else:
        data = LaplaceExpr.xreplace({ini.laplace: sp.I*ini.frequency})
    #data = sp.N(normalizeRational(data, ini.frequency))
    data = sp.N(data)
    if ini.frequency in data.atoms(sp.Symbol):
        try:
            func = sp.lambdify(ini.frequency, data, ini.lambdify)
            phase = np.angle(func(f))
        except BaseException:
            phase = []
            for i in range(len(f)):
                try:
                    phase.append(np.angle(data.xreplace({ini.frequency: f[i]})))
                except BaseException:
                    phase.append(0)
    elif data >= 0:
        phase = [0 for i in range(len(f))]
    elif data < 0:
        phase = [np.pi for i in range(len(f))]
    try:
        phase = np.unwrap(phase)
    except BaseException:
        pass
    if ini.hz:
        phase = phase * 180/np.pi
    return phase

def _delayFunc_f(LaplaceExpr, f, delta=10**(-ini.disp)):
    """
    Calculates the group delay at the real frequency f (Fourier) from the
    univariate function 'LaplaceExpr' of the Laplace variable.

    If ini.hz == true, the Laplace variable will be replaced with
    2*sp.pi*sp.I*ini.frequency.

    If ini.hz == False, the Laplace variable will be replaced with
    sp.I*ini.frequency.

    :param LaplaceExpr: Univariate function of the Laplace variable.
    :type LaplaceExpr: sympy.Expr

    :param f: Frequency value (*float*), or a numpy array with frequency values
              (*float*).

    :return: Group delay at the specified frequency, or list with group delays
             at the specified frequencies.

    :rtype: float, numpy.array
    """
    # Numeric implementation (2026-07-11): evaluate the complex response and
    # differentiate the unwrapped phase with groupDelay() — the former
    # symbolic two-point delta trick crashed on object-dtype lambdify
    # results (sympy Float coefficients) and was less accurate. The *delta*
    # parameter is kept for call compatibility but no longer used.
    H = _freq_response(LaplaceExpr, f)
    if H is not None:
        f = np.asarray(f, dtype=float)
        return groupDelay(f, np.real(H), np.imag(H), Hz=ini.hz)
    if type(f) == list:
        f = np.array(f)
    if ini.hz == True:
        data = LaplaceExpr.xreplace({ini.laplace: 2*sp.pi*sp.I*ini.frequency})
    else:
        data = LaplaceExpr.xreplace({ini.laplace: sp.I*ini.frequency})
    if ini.frequency in data.atoms(sp.Symbol):
        #data = sp.N(normalizeRational(data, ini.frequency))
        data = sp.N(data)
        try:
            func = sp.lambdify(ini.frequency, data, ini.lambdify)
            H = np.asarray(func(f), dtype=complex)
            if H.shape != np.shape(f):
                H = np.full(np.shape(f), complex(H))   # constant response
        except BaseException:
            H = np.array([complex(data.xreplace({ini.frequency: float(v)}))
                          for v in f])
        return groupDelay(f, np.real(H), np.imag(H), Hz=ini.hz)
    return np.zeros(len(f))

def _doCDSint(noiseResult, tau, fmin, fmax, method, points=0):
    """
    Returns the integral from ini.frequency = f_min to ini.frequency = f_max,
    of a noise spectrum after multiplying it with (2*sin(pi*ini.frequency*tau))^2

    :param noiseResult: sympy expression of a noise density spectrum in V^2/Hz or A^2/Hz
    :type noiseResult: sympy.Expr, sympy.Symbol, int or float

    :param tau: Time between two samples
    :type tau: sympy.Expr, sympy.Symbol, int or float

    :param fmin: Lower limit of the integral
    :type fmin: sympy.Expr, sympy.Symbol, int or float

    :param fmax: Upper limit of the integral
    :type fmax: sympy.Expr, sympy.Symbol, int or float
    
                   - "auto": automatic selection of integration method
                   - "symbolic": forces symbolic integration 
                   - "scipy": numeric integration using scipy.integrate.quad
                   - "log": numeric integration using numpy.trapezoid with a
                            logarithmic frequency sweep from f_min to f_max 
                            and the number of points set by points
                   - "lin": numeric integration using numpy.trapezoid with a
                            linear frequency sweep from fmin to fmax 
                            and dx=(fmax-fmin)/points
                   - "list": numeric integration using numpy.trapezoid with frequency
                             points taken from points.
                     
                   Defaults to 'auto'
                   
    :type method: str
    
    :param points: Number of frequency points for integration for method="lin"
                   and method="log", or a list with points. Defaults to 0.
                   If type(points) == list f_min, and f_max will be ignored.
    :type points: int, list

    :return: integral of the spectrum from f_min to f_max after corelated double sampling
    :rtype: sympy.Expr, sympy.Symbol, int or float
    """
    # method is determined by parent routine
    _phi = sp.Symbol('_phi', positive=True)
    lim_l = sp.simplify(fmin*tau*sp.pi)
    lim_u = sp.simplify(fmax*tau*sp.pi)
    noiseResult *= ((2*sp.sin(sp.pi*ini.frequency*tau)))**2
    noiseResult = noiseResult.xreplace({ini.frequency: _phi/tau/sp.pi})
    if method == "symbolic":  
        try:
            noiseResult = assumePosParams(noiseResult)
            noiseResultCDSint = sp.integrate(
                sp.simplify(noiseResult/sp.pi/tau), (_phi, lim_l, lim_u))
        except:
            print("ERROR: cannot evaluate integral symbolically.")
            noiseResultCDSint = None  
    else:
        # Use numeric integration
        noise_spectrum    = sp.lambdify( _phi,  sp.N(noiseResult/sp.pi/tau))
        noiseResultCDSint = 0
        lim_l             = float(lim_l)
        lim_u             = float(lim_u)
        i                 = 1
        start             = lim_l
        if method == "scipy":
            while i * np.pi < lim_u:
                noiseResultCDSint += quad(noise_spectrum, start, i*np.pi)[0]
                i += 1
                start += np.pi
            noiseResultCDSint += quad(noise_spectrum, start, lim_u)[0]
        elif method == "lin":
            while i * np.pi < lim_u:
                x = np.linspace(start, i*np.pi, points)
                noiseResultCDSint += trapezoid(noise_spectrum(x), x)
                i += 1
                start += np.pi
            x = np.linspace(start, lim_u, points)
            noiseResultCDSint += trapezoid(noise_spectrum(x), x)
        elif method== "log":
            x = np.geomspace(start, i*np.pi, points)
            while i * np.pi < lim_u:
                noiseResultCDSint += trapezoid(noise_spectrum(x), x)
                i += 1
                start += np.pi
                x = np.linspace(start, i*np.pi, points)
            x = np.linspace(start, lim_u, points)
            noiseResultCDSint += trapezoid(noise_spectrum(x), x)
        elif method == "list":
            noiseResultCDSint += trapezoid(noise_spectrum(points), points)
    return noiseResultCDSint

def doCDS(result, tau):
    """
    Returns a copy of the noise execution result with all onoise results in it
    multiplied with (2*sin(pi*ini.frequency*tau))^2, and deleted inoise results.

    :param result: sympy instruction object, or variable
    :type result: sympy.instruction, int, float, sympy.Expr

    :param tau: Time between two samples
    :type tau: sympy.Expr, sympy.Symbol, int or float

    :return: sympy instruction object
    :rtype: sympy.instruction
    """
    cpy_result = deepcopy(result)
    try:
        terms = cpy_result.onoiseTerms.keys()
        if type(cpy_result.onoise) == list:
            for i in range(len(cpy_result.onoise)):
                cpy_result.onoise[i] *= (2*sp.sin(sp.pi*ini.frequency*tau))**2
                for term in terms:
                    cpy_result.onoiseTerms[term][i] *= (2*sp.sin(sp.pi*ini.frequency*tau))**2
            cpy_result.inoise = []
            for term in cpy_result.inoiseTerms.keys():
                cpy_result.inoiseTerms[term] = []
        else:
            cpy_result.onoise *= (2*sp.sin(sp.pi*ini.frequency*tau))**2
            cpy_result.inoise = None
            for term in terms:
                cpy_result.onoiseTerms[term] *= (2*sp.sin(sp.pi*ini.frequency*tau))**2
                cpy_result.inoiseTerms[term] = None
    except AttributeError:
        cpy_result *= (2*sp.sin(sp.pi*ini.frequency*tau))**2
    return cpy_result

def routh(charPoly, eps=sp.Symbol('epsilon')):
    """
    Returns the Routh array of a polynomial of the Laplace variable (ini.laplace).

    :param charPoly: Expression that can be written as a polynomial of the Laplace variable (ini.laplace).
    :type charPoly:  sympy.Expr

    :param eps:      Symbolic variable used to indicate marginal stability. Use a symbol that is not present in *charPoly*.
    :type eps:       sympy.Symbol

    :return: Routh array
    :rtype:  sympy.Matrix

    :Example:

    >>> # ini.laplace = sp.Symbol('s')
    >>> s, eps = sp.symbols('s, epsilon')
    >>> charPoly = s**4+2*s**3+(3+k)*s**2+(1+k)*s+(1+k)
    >>> M = routh(charPoly, eps)
    >>> print(M.col(0)) # Number of roots in the right half plane is equal to
    >>>                 # the number of sign changes in the first column of the
    >>>                 # Routh array
    Matrix([[1], [2], [k/2 + 5/2], [(k**2 + 2*k + 1)/(k + 5)], [k + 1]])
    """
    coeffs = sp.Poly(charPoly, ini.laplace).all_coeffs()
    orders = len(coeffs)
    dim = int(np.ceil(orders/2))
    M = [[0 for i in range(dim)] for i in range(orders)]
    M = sp.Matrix(M)
    # Fill the first two rows of the matrix
    for i in range(dim):
        # First row with even orders
        M[0, i] = coeffs[2*i]
        # Second row with odd orders
        # Zero at the last position if the highest order is even
        if 2*i+1 < orders:
            M[1, i] = coeffs[2*i+1]
        else:
            M[1, i] = 0
    # Calculate all other coefficients of the matrix
    for i in range(2, orders):
        # print(M.row(i-1))
        if M.row(i-1) == sp.Matrix(sp.zeros(1, dim)):
            # Calculate the auxiliary polynomial
            for j in range(dim):
                M[i-1, j] = M[i-2, j]*(orders-i+1-2*j)
        for j in range(dim):
            if M[i-1, 0] == 0:
                M[i-1, 0] = eps
            if j + 1 >= dim:
                subMatrix = sp.Matrix([[M[i-2, 0], 0], [M[i-1, 0], 0]])
            else:
                subMatrix = sp.Matrix(
                    [[M[i-2, 0], M[i-2, j+1]], [M[i-1, 0], M[i-1, j+1]]])
            M[i, j] = sp.simplify(-1/M[i-1, 0]*subMatrix.det())
    return M

def equateCoeffs(protoType, transfer, noSolve=[], numeric=True):
    """
    Returns the solutions of the equation transferFunction = protoTypeFunction.

    Both transfer and prototype should be Laplace rational functions.
    Their numerators should be polynomials of the Laplace variable of equal
    order and their denominators should be polynomials of the Laplace variable
    of equal order.

    :param protoType: Prototype rational expression of the Laplace variable
    :type protoType: sympy.Expr
    :param transfer:

    Transfer fucntion of which the parameters need to be
    solved. The numerator and the denominator of this rational
    expression should be of the same order as those of the
    prototype.

    :type transfer: sympy.Expr

    :param noSolve: List with variables (*str, sympy.core.symbol.Symbol*) that do not need
                    to be solved. These parameters will remain symbolic in the
                    solutions.

    :type noSolve: list

    :param numeric: True will convert numeric results with floats instead of rationals

    :type numeric: bool

    :return: Dictionary with key-value pairs:

             - key: name of the parameter (*sympy.core.symbol.Symbol*)
             - value: solution of this parameter: (*sympy.Expr, int, float*)

    :rtype: dict
    """
    values = {}
    pars = list(set(list(protoType.atoms(sp.Symbol)) +
                list(transfer.atoms(sp.Symbol))))
    for i in range(len(noSolve)):
        noSolve[i] = sp.Symbol(str(noSolve[i]))
    params = []
    for par in pars:
        if par != ini.laplace and par not in noSolve:
            params.append(par)
    gainP, pN, pD = coeffsTransfer(protoType)
    gainT, tN, tD = coeffsTransfer(transfer)
    if len(pN) != len(tN) or len(pD) != len(tD):
        print('Error: unequal orders of prototype and target.')
    equations = []
    for i in range(len(pN)):
        eqn = sp.Eq(pN[i], tN[i])
        if eqn != True:
            equations.append(eqn)
    for i in range(len(pD)):
        eqn = sp.Eq(pD[i], tD[i])
        if eqn != True:
            equations.append(eqn)
    eqn = sp.Eq(gainP, gainT)
    if eqn != True:
        equations.append(eqn)
    try:
        solution = sp.solve(equations, (params))[0]
        if type(solution) == dict:
            values = solution
            if numeric:
                for key in values.keys():
                    values[key] = sp.N(values[key])
        else:
            for i in range(len(params)):
                if numeric:
                    values[params[i]] = sp.N(solution[i])
                else:
                    values[params[i]] = solution[i]
    except BaseException:
        exc_type, value, exc_traceback = sys.exc_info()
        print('\n', value)
        print('Error: equateCoeffs(): could not solve equations.')
    return values

def step2PeriodicPulse(ft, t_pulse, t_period, n_periods):
    """
    Converts a step response in a periodic pulse response. Works with symbolic
    and numeric time functions.

    For evaluation of numeric values, use the SLiCAP function: _makeNumData().

    :param ft: Time function f(t)
    :type ft: sympy.Expr

    :param t_pulse: Pulse width
    :type t_pulse: int, float

    :param t_period: Pulse period
    :type t_period: int, float

    :param n_periods: Number of pulses
    :type n_periods: int

    :return: modified time function
    :rtype: sympy.Expr
    """
    t = sp.Symbol('t')
    # A step response from the inverse Laplace transform already carries its
    # Heaviside(t); only a bare f(t) gets one (2026-09-21).
    if not any(h.args[0] == t for h in ft.atoms(sp.Heaviside)):
        ft *= sp.Heaviside(t, 1)
    ft_out = ft
    n_edges = 2*int(n_periods) - 1
    t_delay = 0
    if t in ft.atoms(sp.Symbol):
        for i in range(n_edges):
            if i % 2 == 0:
                t_delay += t_pulse
                ft_out -= ft.xreplace({t: sp.UnevaluatedExpr(t - t_delay)})
            else:
                t_delay += t_period - t_pulse
                ft_out += ft.xreplace({t: sp.UnevaluatedExpr(t - t_delay)})
    else:
        print("Error: expected a time function f(t).")
    return ft_out

def butterworthPoly(n):
    """
    Returns a narmalized Butterworth polynomial of the n-th order of the
    Laplace variable.

    Zero-frequency value = 1, -3dB frequency (magnitude = 2) is 1 rad/s.

    :param n: order
    :type n: int

    :return: Butterworth polynomial of the n-th order of the Laplace variable
    :rtype: sympy.Expression
    """
    s = ini.laplace
    if n % 2:
        P_s = (s+1)
        for i in range(int((n-1)/2)):
            k = i + 1
            P_s *= (s**2-2*s*sp.cos((2*k+n-1)*sp.pi/2/n)+1)
    else:
        P_s = 1
        for i in range(int(n/2)):
            k = i + 1
            P_s *= (s**2-2*s*sp.cos((2*k+n-1)*sp.pi/2/n)+1)
    P_s = sp.simplify(P_s)
    return P_s

def besselPoly(n):
    """
    Returns a normalized Bessel polynomial of the n-th order of the Laplace
    variable.

    Zero-frequency value = 1, -3dB frequency (magnitude = 2) is 1 rad/s.

    :param n: order
    :type n: int

    :return: Bessel polynomial of the n-th order of the Laplace variable
    :rtype: sympy.Expression
    """
    s = ini.laplace
    P_s = 0
    for k in range(n+1):
        P_s += (sp.factorial(2*n-k)/((2**(n-k)) *
                sp.factorial(k)*sp.factorial(n-k)))*s**k
    P_s = sp.simplify(P_s/P_s.xreplace({s: 0}))
    # Normalize 3 dB frequency
    w = sp.Symbol('w', real=True)
    B_w = sp.Abs(P_s.xreplace({s: sp.I*w}))**2
    func = sp.lambdify(w, B_w - 2)
    w3dB = float2rational(fsolve(func, 10)[0])
    P_s = P_s.xreplace({s: s*w3dB})
    return P_s

def chebyshev1Poly(n, ripple):
    """
    Returns a normalized Chebyshev polynomial of the n-th order of the Laplace
    variable, with a ripple of <ripple> dB

    Zero-frequency value = 1, -3dB frequency (magnitude = 2) is 1 rad/s.

    :param n: order
    :type n: int

    :return: Chebyshev polynomial of the n-th order of the Laplace variable
    :rtype: sympy.Expression
    """
    s = ini.laplace
    eps = np.sqrt(10**(ripple/10)-1)
    h = np.tanh((1/n)*np.arcsinh(1/eps))
    def a_i(i, n, h): return np.sqrt(
        1/(1-h**2) - (np.sin((2*i-1)/n*np.pi/2))**2)

    def b_i(i, n, h): return np.sqrt(1 + 1/(h*np.tan((2*i-1)/n*np.pi/2))**2)/2
    if n % 2:
        P_s = s*np.sqrt(1-h**2)/h + 1
        order = int((n-1)/2)
    else:
        P_s = 1
        order = int(n/2)
    for i in range(1, order+1):
        P_s *= (s/a_i(i, n, h))**2 + s/(a_i(i, n, h)*b_i(i, n, h)) + 1
    # Normalize 3 dB frequency
    w = sp.Symbol('w', real=True)
    B_w = sp.Abs(P_s.xreplace({s: sp.I*w}))**2
    func = sp.lambdify(w, B_w - 2)
    w3dB = float2rational(fsolve(func, 10)[0])
    P_s = P_s.xreplace({s: s*w3dB})
    return P_s

def _doVarNoiseData(noiseData, numeric, method, CDS, tau, fmin, fmax, points, wf):
    """
    Calculates and returns total variance of noise spectra.
    
    :param noiseData: 
        
        a. Dictionary with key-value pairs:
        
          - keys (str): names of noise sources
          - value (expr, list): input or output referred noise spectrum or list with spectra
        
        b. Expression of a noise spectrum or a list of expressions
        
    :type param: dict
    
    :param numeric: True if result needs to be numeric
    :type numeric: Bool
    
    :param method: Integration method, implemented methods are:
        
                   - "auto": automatic selection of integration method
                   - "symbolic": forces symbolic integration 
                   - "scipy": numeric integration using scipy.integrate.quad
                              CDS will use integration per section f=1/tau
                   - "log": numeric integration using numpy.trapezoid with a
                            logarithmic frequency sweep from f_min to f_max 
                            and the number of points (CDS: per section) set by points
                   - "lin": numeric integration using numpy.trapezoid with a
                            linear frequency sweep from fmin to fmax 
                            and the number of points (CDS: per section) set by points
                   - "list": numeric integration using numpy.trapezoid with frequency
                             points taken from points (CDS: switches method to 'scipy').
                     
                   Defaults to 'auto'
                   
    :type method: str

    :param CDS: True if correlated double sampling is required, defaults to False
                If True parameter 'tau' must be given a nonzero finite value
                (can be symbolic). 
                If method=="log" a logarithmic frequency seep will be used from 
                the lowest frequency until the frequency of the first notch: 
                f=1/tau. Linear sweeping will be used for all other frequency 
                segments.
                The number of points per segment will be set to points.
                If type(points) == list, the method will be set to 'scipy'.
    :type CDS: Bool

    :param tau: CDS delay time
    :type tau: str, int, float, sp.Symbol

    :param fmin: Lower limit of the frequency range in Hz.
    :type fmin: str, int, float, sp.Symbol

    :param fmax: Upper limit of the frequency range in Hz.
    :type fmax: str, int, float, sp.Symbol
    
    :param points: Number of frequency points for integration for method="lin"
                   and method="log", or a list with points. Defaults to 0.
                   If type(points) == list f_min, and f_max will be ignored.
    :type points: int, list
    
    :param wf: Frequency weighting function (H(s) or H(f))
    :type wf: str, int, float, sympy expr

    :return: RMS noise over the frequency interval.

            - An expression or value if parameter stepping of the instruction is disabled.
            - A list with expressions or values if parameter stepping of the instruction is enabled.
    :rtype: int, float, sympy.Expr

    """
    errors = False
    if type(wf) == int or type(wf) == float or type(wf) == str:
        wf = _sympify(wf)
    if numeric == True:
        wf = sp.N(wf)
    if ini.laplace in wf.atoms(sp.Symbol):
        wf = wf.subs(ini.laplace, 2*sp.pi*sp.I*ini.frequency)
        wf = assumePosParams(wf)  
        sq_mag_wf = clearAssumptions(sp.simplify(sp.re(wf)**2 + sp.im(wf)**2))
        sq_mag_wf = float2rational(sq_mag_wf)
    else:
        sq_mag_wf = wf**2
    if type(noiseData) == dict:
        noiseSources = list(noiseData.keys())
        if type(noiseData[noiseSources[0]]) == list:
            numSteps = len(noiseData[noiseSources[0]])
        else:
            numSteps = 1
    else:
        if type(noiseData) != list:
            noiseData = [noiseData]
        numSteps = len(noiseData)
        noiseDataDict = {}
        noiseDataDict[0] = noiseData
        noiseData = noiseDataDict
        noiseSources = [0]
    if fmin == sp.oo or fmin == -sp.oo:
        print("Error: lower limit of frequency range cannot be infinite.")
        errors = True
    if fmax == -sp.oo:
        print("Error: frequency range must be positive.")
        errors = True
    if fmax == sp.oo:      
        # Use symbolic integration
        numlimits = False
    else:
        try:
            fmin = float(fmin)
            fmax = float(fmax)
            numlimits = True
        except TypeError:
            numlimits = False
    if numlimits and (fmax <= fmin or fmin < 0 or fmax <=0):
        print("Error in frequency range.")
        errors = True
    if method.lower() == 'list':
        if type(points) == list:
            fmin = points[0]
            fmax = points[-1]
        else:
            print("Error: expected a list with frequencies.")
            errors = True
    var = []
    if not errors:
        for i in range(numSteps):
            var_i    = sp.N(0)
            for src in noiseSources:
                if type(noiseData[src]) != list:
                    data = noiseData[src]
                else:
                    data = noiseData[src][i]
                if numeric:
                    data = sp.N(data) 
                if data != 0:
                    data *= sq_mag_wf
                    data = clearAssumptions(float2rational(data))
                    params = data.atoms(sp.Symbol)
                    if ini.frequency not in params and CDS == False:
                        var_i += data * (fmax - fmin)
                    else:
                        # Determine best method for this term if method="auto"
                        if method == "auto":
                            no_params = False
                            if len(params) == 0 or (len(params) == 1 and ini.frequency in params):
                                no_params = True
                            if not no_params or not numlimits:
                                int_method = "symbolic"
                            elif numlimits:
                                if type(points) == list:
                                    if len(points) > 1:
                                        int_method = "list"
                                    else:
                                        int_method = "scipy"
                                elif int(points) <= 2:
                                    int_method = "scipy"
                                elif int(points) > 2:
                                    if fmin > 0 and CDS == False:
                                     int_method = "log"
                                    else:
                                        int_method = "lin"
                                else:
                                    int_method = "symbolic"
                        else:
                            int_method = method
                        if CDS:
                            var_i += _doCDSint(data, tau, fmin, fmax, method=int_method, points=points)
                        elif int_method == "symbolic":
                            func = assumePosParams(data)
                            var_i += sp.integrate(func, [ini.frequency, fmin, fmax])
                        else:
                            noise_spectrum = sp.lambdify(
                                ini.frequency, sp.N(data))
                            if int_method == "scipy":
                                term = quad(noise_spectrum, fmin, fmax)[0]
                                var_i += term
                            elif int_method == "lin":
                                x = np.linspace(fmin, fmax, points)
                                term = trapezoid(noise_spectrum(x), x=x)
                                var_i += term
                            elif int_method == "list":
                                term = trapezoid(noise_spectrum(points), x=points)
                                var_i += term
                            elif int_method == "log":
                                x = np.geomspace(fmin, fmax, points)
                                term = trapezoid(noise_spectrum(x), x=x)
                                var_i += term
            if numeric == True:
                var.append(sp.N(clearAssumptions(sp.expand(var_i))))
            else:
                var.append(clearAssumptions(sp.expand(var_i)))
    return var

def _varNoise(noiseResult, noise, fmin, fmax, source=None, CDS=False, tau=None, 
              method="auto", points=0, wf=1):
    """
    """
    errors = 0
    var = []
    if type(source) != list:
        sources = [source]
    else:
        sources = source
    numlimits = False
    if CDS:
        if tau == None:
            print(
                "Error: rmsNoise() with CDS=True requires a nonzero finite value for 'tau'.")
            errors += 1
        else:
            try:
                tau = _sympify(str(tau))
            except sp.SympifyError:
                print("Error in expression: rmsNoise( ... , tau =", tau, ").")
                errors += 1
    fMi = _checkNumber(fmin)
    fMa = _checkNumber(fmax)
    if fMi != None:
        # Numeric value for fmin
        fmin = fMi
    if fMa != None:
        # Numeric value for fmax
        fmax = fMa
    if fMi != None and fMa != None:
        if fMi >= fMa:
            # Numeric values for fmin and fmax but fmin >= fmax
            print("Error in frequency range specification.")
            errors += 1
        elif fMi == 0 and method == "log":
            print("Error: method='log' cannot be combined with fmin=0.")
            errors += 1
        elif fMa > fMi:
            # Numeric values for fmin and fmax and fmax >= fmin
            numlimits = True
        if numlimits:
            fmax = float(fmax)
            fmin = float(fmin)
            
    if noiseResult.dataType != 'noise':
        print("Error: expected dataType noise, got: '{0}'.".format(
            noiseResult.dataType))
        errors += 1
    
    if method != "symbolic" and numlimits == True:
        if noise == "onoise": 
            if type(noiseResult.onoise) != list:
                spectra = [noiseResult.onoise]
            else:
                spectra = noiseResult.onoise
        elif noise == "inoise":
            if type(noiseResult.inoise) != list:
                spectra = [noiseResult.inoise]
            else:
                spectra = noiseResult.inoise
        params = []
        for i in range(len(spectra)):
            params += list(sp.N(spectra[i]).atoms(sp.Symbol))
            params = set(params)                
        if len(params) > 1 or (len(params) == 1 and ini.frequency not in params):
            if method != "symbolic" and method !="auto":
                print("Error: found symbolic data, cannot perform numeric integration.")
                errors += 1
        elif method == "list": 
            if type(points) != list and len(points) < 2:
                print("Error: missing or incomplete list with frequencies.")
                errors += 1
            else:
                for i in range(1, len(points)):
                    try:
                        points[i] = float(points[i])
                        if points[i] <= points[i-1]:
                            print("Error: improper list with frequencies.")
                            errors += 1
                            break
                    except:
                        print("Error: improper list with frequencies.")
                        errors += 1
                        break
                    if errors:
                        break
        elif method == "lin" or method == "log" or method == "scipy": 
            if not numlimits:
                print("Error: integration method requires numeric frequeny range with fmax > fmin.")
                errors += 1
            if method == "log" and (fmin == 0 or fmax == 0):
                print("Error: logarithmic integration cannot include zero.")
                errors += 1             
    if errors == 0:
        if noise == 'onoise':
            noiseData = noiseResult.onoiseTerms
        elif noise == 'inoise':
            noiseData = noiseResult.inoiseTerms
        names = noiseResult.snoiseTerms.keys()
        if len(sources) == 1 and sources[0] == None:
            pass
        else:
            # Check sources names and add if correct
            noiseDataNew = {}
            for src in sources:
                if src in names:
                    noiseDataNew[src] = noiseData[src]
                elif src != None:
                    print("Error: unknown noise source: '{0}'.".format(src))
                    errors += 1
            noiseData = noiseDataNew
        # Now the actual calculation starts
        var = _doVarNoiseData(noiseData, noiseResult.numeric, method, CDS, tau, 
                              fmin, fmax, points, wf)
    if len(var) == 1:
        var = var[0]
    return var

def rmsNoise(noiseResult, noise, fmin, fmax, source=None, CDS=False, tau=None, 
             method="auto", points=0, wf=1):
    """
    Calculates the RMS source-referred noise or detector-referred noise,
    or the contribution of a specific noise source or a collection of sources
    to it.

    :param noiseResult: Results of the execution of an instruction with data
                        type 'noise'.
    :type noiseResult: SLiCAPinstruction.instruction

    :param noise: 'inoise' or 'onoise' for source-referred noise or detector-
                referred noise, respectively.
    :type noise': str

    :param fmin: Lower limit of the frequency range in Hz.
    :type fmin: str, int, float, sp.Symbol

    :param fmax: Upper limit of the frequency range in Hz.
    :type fmax: str, int, float, sp.Symbol

    :param source: refDes (ID) or list with IDs of noise sources
                of which the contribution to the RMS noise needs to be
                evaluated. Only IDs of current of voltage sources with a
                nonzero value for their 'noise' parameter are accepted.
    :type source: str, list

    :param CDS: True if correlated double sampling is required, defaults to False
                If True parameter 'tau' must be given a nonzero finite value
                (can be symbolic). 
                If method=="log" a logarithmic frequency seep will be used from 
                the lowest frequency until the frequency of the first notch: 
                f=1/tau. Linear sweeping will be used for all other frequency 
                segments.
                The number of points per segment will be set to points.
                If type(points) == list, the method will be set to 'scipy'.
    :type CDS: Bool

    :param tau: CDS delay time
    :type tau: str, int, float, sp.Symbol
    
    :param method: Integration method, implemented methods are:
        
                   - "auto": automatic selection of integration method
                   - "symbolic": forces symbolic integration 
                   - "scipy": numeric integration using scipy.integrate.quad.
                              CDS will use integration per section f=1/tau
                   - "log": numeric integration using numpy.trapezoid with a
                            logarithmic frequency sweep from f_min to f_max 
                            and the number of points (CDS: per section  f=1/tau) set by points
                   - "lin": numeric integration using numpy.trapezoid with a
                            linear frequency sweep from fmin to fmax 
                            and the number of points (CDS: per section  f=1/tau) set by points
                   - "list": numeric integration using numpy.trapezoid with frequency
                             points taken from points (CDS: switches method to 'scipy').
                     
                   Defaults to 'auto'
                   
    :type method: str
    
    :param points: Number of frequency points for integration for method="lin"
                   and method="log", or a list with points. Defaults to 0.
                   If type(points) == list f_min, and f_max will be redefined
                   to the first and the last number in the list.
    :type points: int, list
      
    :param wf: Frequency weighting function (H(s) or H(f))
    :type wf: str, int, float, sympy expr

    :return: RMS noise over the frequency interval.

            - An expression or value if parameter stepping of the instruction is disabled.
            - A list with expressions or values if parameter stepping of the instruction is enabled.
    :rtype: int, float, sympy.Expr
    """
    method = method.lower()
    result = _varNoise(noiseResult, noise, fmin, fmax, source=source, CDS=CDS, 
                       tau=tau, method=method, points=points, wf=wf)
    if type(result) == list:
        rms = [sp.sqrt(item) for item in result]
    else:
        rms = sp.sqrt(result)
    return rms

def PdBm2V(p, r):
    """
    Returns the RMS value of the voltage that generates *p* dBm power
    in a resistor with resistance *r*.

    :param p: Power in dBm
    :type p:  sympy.Symbol, sympy.Expression, int, or float

    :param r: Resistance
    :type r:  sympy.Symbol, sympy.Expression, int, or float

    :return: voltage
    :rtype: sympy.Expression
    """
    voltage = sp.sqrt(r * 0.001*10**(p/10))
    return voltage

def float2rational(expr):
    """
    Converts floats in expr into rational numbers.

    A float is read as the DECIMAL number it displays as: 0.1 becomes 1/10,
    not the binary value a double actually holds
    (3602879701896397/36028797018963968).  Only literal floats are converted;
    symbolic constants and exact numbers are left alone, so
    ``sqrt(2)*x + 0.1*pi + 1/3`` becomes ``sqrt(2)*x + pi/10 + 1/3``.

    :param expr: Sympy expression, matrix, or number in which floats need to
                 be converted into rational numbers.
    :type expr: sympy.Expression, sympy.Matrix, int, float

    :return: expression in which floats have been replaced with rational numbers.
    :rtype:  sympy.Expression
    """
    # ONE reading of a float, whichever way it arrives. A bare number used to
    # go through sp.Rational(float) - the exact BINARY value - while floats
    # inside an expression were read from their printed decimal, so the same
    # 0.1 gave two rationals differing by 1/180143985094819840 and did not
    # cancel. Nothing in SLiCAP hit that branch (sympy sympifies every matrix
    # entry), but exact rank decisions - state-space reduction, pole-zero
    # analysis - are only meaningful with a single definition of "exact"
    # (Anton, 2026-08-16).
    if isinstance(expr, bool):          # bool is a subclass of int
        return expr
    if isinstance(expr, numbers.Integral):
        return expr                     # ints are exact already
    if isinstance(expr, numbers.Real) and not isinstance(expr, sp.Basic):
        # Python and numpy floats: sympify FIRST, so a bare float and a sympy
        # Float of the same value read the same text (repr() of a Python float
        # prints one digit more than sympy's Float, which would disagree).
        return sp.Rational(str(sp.Float(expr)))
    try:
        expr = expr.xreplace({n: sp.Rational(str(n))
                             for n in expr.atoms(sp.Float)})
    except AttributeError:
        pass
    return expr

def rational2float(expr, intlen=0):
    """
    Converts the rational numbers in expr into floats, except the exponents
    of roots: an exponent 1/n or -1/n, with n an integer, is kept, so that a
    root is displayed as a root. Other rational exponents, such as 41/50,
    become floats. A rational p/q whose numerator and denominator both have
    at most intlen digits is kept as a fraction. Only the parts of expr that
    change are rebuilt.

    :param expr: Sympy expression or matrix in which rational numbers need
                 to be converted into floats.
    :type expr: sympy.Expression

    :param intlen: Maximum number of digits of the numerator and of the
                   denominator of a rational that is kept as a fraction.
                   Defaults to 0: all rationals become floats.
    :type intlen: int

    :return: expression in which rational numbers have been replaced with
             floats, except the exponents of roots and the rationals with
             at most intlen digits.
    :rtype:  sympy.Expression
    """
    if isinstance(expr, sp.MatrixBase):
        return expr.applyfunc(lambda e: rational2float(e, intlen))
    if not isinstance(expr, sp.Basic):
        return expr
    if isinstance(expr, sp.Rational) and not isinstance(expr, sp.Integer):
        if len(str(abs(expr.p))) <= intlen and len(str(expr.q)) <= intlen:
            return expr
        return sp.Float(expr, ini.disp)
    if (isinstance(expr, sp.Pow) and isinstance(expr.exp, sp.Rational)
            and abs(expr.exp.p) == 1 and expr.exp.q > 1):
        base = rational2float(expr.base, intlen)
        return expr if base == expr.base else expr.func(base, expr.exp)
    args = [rational2float(arg, intlen) for arg in expr.args]
    if all(new is old for new, old in zip(args, expr.args)):
        return expr
    return expr.func(*args)

def roundN(expr, numeric=False, intlen=0):
    """
    Rounds all float and rational numbers in an expression to ini.disp digits,
    and converts integers into floats if their number of digits exceeds ini.disp.
    Rationals whose numerator and denominator have at most intlen digits are
    kept as fractions (see :func:`rational2float`).

    :param expr: Input expression
    :type expr: sympy.Expr

    :param numeric: True if numeric evaluation (pi = 3.14...) must be done
    :type numeric: Bool

    :param intlen: Maximum number of digits of the numerator and of the
                   denominator of a rational that is kept as a fraction.
                   Defaults to 0: all rationals become floats.
    :type intlen: int

    :return: modified expression
    :rtype: sympy.Expr
    """
    if not isinstance(expr, sp.core.Basic):
        try:
            expr = _sympify(str(expr))
        except sp.SympifyError:
            print("Error in expression:", expr)
            return None
    if numeric:
        expr = sp.N(expr, ini.disp)
    else:
        # Convert rationals into floats
        expr = rational2float(expr, intlen)
    # Clean-up the expression
    try:
        # Round floats to display accuracy
        expr = expr.xreplace({n: sp.Float(n, ini.disp)
                             for n in expr.atoms(sp.Float)})
        # Convert floats to int if they can be displayed as such
        maxInt = 10**ini.disp
        floats = expr.atoms(sp.Float)
        for flt in floats:
            intNumber = int(flt)
            if float(intNumber) == float(flt) and sp.Abs(flt) < maxInt:
                expr = expr.xreplace({flt: intNumber})
        # Replace large integers with floats
        ints = expr.atoms(sp.Integer)
        for integer in ints:
            if sp.Abs(integer) >= maxInt:
                expr = expr.xreplace({integer: sp.Float(integer, ini.disp)})
    except AttributeError:
        pass
    return expr

def _poles_residues(num, den, s, integrate=False):
    """Poles with multiplicity and, for simple poles, the residues of the
    rational ``num/den`` in *s* with numeric coefficients.

    This is the partial fraction expansion of SLiCAP, lifted out of
    :func:`ilt` on 2026-11-16 so that :func:`laplace2z` uses the same
    roots and residues (scipy's ``residue()`` was REJECTED: it has given
    wrong residues; Anton, 2026-11-16). The numerics are those of
    :func:`ilt` unchanged: roots from numpy's polynomial root finder on
    coefficients scaled by their largest magnitude (roots are
    scale-invariant, and leading-coefficient ratios can overflow
    float64), residues as num(p_k) / prod(p_k - p_j) in sympy precision.

    A numeric shortcut for simple poles (_ilt_numeric_simple, 2026-07-13)
    was tried and REMOVED on 2026-09-11: its float64 residue chop
    flattened genuine pole pairs for two months, and once made accurate
    (mpmath) it was no faster than this path (0.91 s vs 0.67 s on a
    17-pole driver). Anton: "maybe my ILT was slow, but scipy residues
    are wrong."

    :param num: numerator, polynomial in *s*
    :param den: denominator, polynomial in *s*
    :param s: the variable
    :param integrate: True appends a pole at s = 0 (multiplies by 1/s)

    :return: ``(rootDict, numPoly, residues)``: the poles with their
             multiplicity in the order of the root finder; the numerator
             as ``sympy.Poly`` divided by the leading denominator
             coefficient; and ``{pole: complex residue}`` when all poles
             are simple, else None.
    :rtype: tuple
    """
    polyDen = sp.Poly(den, s)
    gainD = sp.Poly.LC(polyDen)
    denCoeffs = polyDen.all_coeffs()
    scaleD = max(sp.Abs(c) for c in denCoeffs)
    denCoeffs = [sp.N(coeff/scaleD) for coeff in denCoeffs]
    if integrate:
        denCoeffs.append(0)
    denP = Polynomial(np.array(denCoeffs[::-1], dtype=float))
    rts = denP.roots()
    rootDict = {}
    for rt in rts:
        if rt not in rootDict.keys():
            rootDict[rt] = 1
        else:
            rootDict[rt] += 1
    polyNum = sp.Poly(num, s)
    numCoeffs = polyNum.all_coeffs()
    numCoeffs = [sp.N(numCoeff/gainD) for numCoeff in numCoeffs]
    numP = sp.Poly(numCoeffs, s)
    residues = None
    if len(rootDict) and max(rootDict.values()) == 1:
        residues = {}
        for root in rootDict.keys():
            fs = numP.as_expr()
            for rt in rootDict.keys():
                if rt != root:
                    fs /= (s-rt)
            residues[root] = complex(sp.N(fs.xreplace({s: root})))
    return rootDict, numP, residues


def ilt(expr, s, t, integrate=False):
    """
    Returns the Inverse Laplace Transform f(t) of an expression F(s) for t > 0.

    :param expr: Function of the Laplace variable F(s).
    :type expr: Sympy expression, integer, float, or str.

    :param s: Laplace variable
    :type s: sympy.Symbol

    :param t: time variable
    :type t: sympy.Symbol

    :param integrate: True multiplies expr with 1/s, defaults to False
    :type integrate: Bool

    :return: Inverse Laplace Transform f(t)
    :rtype: sympy.Expr
    """
    inv_laplace = None
    if type(expr) == float or type(expr) == int:
        expr = sp.N(expr)
    elif type(expr) == str:
        expr = _sympify(expr)
    variables = sp.N(expr).atoms(sp.Symbol)
    if len(variables) == 0 or s not in variables:
        inv_laplace = sp.DiracDelta(t)*expr
    elif len(variables) == 1 and s in variables:
        num, den = expr.as_numer_denom()
        if num.is_polynomial() and den.is_polynomial():
            # Cancel exact common polynomial factors first: uncancelled
            # factors (e.g. determinant ratios that are no longer
            # normalized at compute time) add spurious pole/zero pairs to
            # the result and can push the coefficient spread past the
            # float64 range below (found in a test project, 2026-07-13).
            try:
                num, den = sp.cancel(num/den).as_numer_denom()
            except sp.PolynomialError:
                pass
            rootDict, num, residues = _poles_residues(num, den, s,
                                                      integrate=integrate)
            rts = rootDict.keys()
            if residues is not None:
                # All poles simple. The real time function is assembled
                # term by term from the residues of _poles_residues(),
                # Re(c e^(p t)) = e^(sigma t) (Re c cos(omega t) - Im c sin(omega t)),
                # summed over ALL roots (a conjugate pair adds to its real
                # part by construction). This replaces as_real_imag() on the
                # whole sum, which took three quarters of the time on a
                # 17-pole transfer (profiled 2026-09-11) without changing a
                # number: same roots, same residues. Nothing is chopped: a
                # real root of a real polynomial comes back with an exactly
                # zero imaginary part (Anton, 2026-09-11).
                terms = []
                for root, c in residues.items():
                    sigma, omega = float(sp.re(root)), float(sp.im(root))
                    decay = sp.exp(sigma*t) if sigma != 0.0 else sp.S.One
                    if omega == 0.0:
                        terms.append(c.real*decay)
                    else:
                        terms.append(decay*(c.real*sp.cos(omega*t)
                                            - c.imag*sp.sin(omega*t)))
                inv_laplace = sp.Add(*terms)
            else:
                # repeated poles: residues by differentiation, real part symbolically
                inv_laplace = 0
                for root in rts:
                    # get root multiplicity
                    n = rootDict[root]
                    # build the function
                    fs = num.as_expr()*sp.exp(s*t)
                    for rt in rts:
                        if rt != root:
                            fs /= (s-rt)**rootDict[rt]
                    # calculate residue
                    if n == 1:
                        inv_laplace += fs.xreplace({s: root})
                    else:
                        inv_laplace += (1/sp.factorial(n-1)) * \
                            sp.diff(fs, (s, n-1)).xreplace({s: root})

                inv_laplace = assumeRealParams(inv_laplace)
                inv_laplace = inv_laplace.as_real_imag()[0]
                if sp.I in inv_laplace.atoms():
                    inv_laplace = inv_laplace.rewrite(sp.cos).simplify().trigsimp()
                inv_laplace = clearAssumptions(inv_laplace)
        else:
            # If the numerator or denominator cannot be written as a polynomial in 's':
            # use the sympy inverse_laplace_transform() method
            inv_laplace = _symilt(expr, s, t, integrate=integrate)
    else:
        # If one or more polynomial coefficients are symbolic:
        # use the sympy inverse_laplace_transform() method
        inv_laplace = _symilt(expr, s, t, integrate=integrate)
    return inv_laplace

def _symilt(expr, s, t, integrate=False):
    """
    Returns the Inverse Laplace Transform f(t) of an expression F(s) for t > 0.

    :param expr: Function of the Laplace variable F(s).
    :type expr: Sympy expression.

    :param s: Laplace variable
    :type s: sympy.Symbol

    :param t: time variable
    :type t: sympy.Symbol

    :param integrate: True multiplies expr with 1/s, defaults to False
    :type integrate: Bool

    return: Inverse Laplace Transform f(t)
    :rtype: sympy.Expr
    """
    if integrate:
        expr = expr/s
    inv_laplace = sp.inverse_laplace_transform(expr, s, t)
    # Remove the Heaviside function; positive time only
    return inv_laplace.replace(sp.Heaviside(t), 1)

# ---------------------------------------------------------------------------
# Discrete time: Laplace to z, sections, z to Fourier (2026-11-16)
# ---------------------------------------------------------------------------

_BILINEAR = ("bilinear", "tustin")


def _laplaceRational(expr):
    """``(num, den)`` as ``sympy.Poly`` in ``ini.laplace`` of a rational
    expression, common factors cancelled. Raises ``ValueError`` when
    *expr* is not rational in the Laplace variable."""
    expr = _checkExpression(expr)
    s = ini.laplace
    num, den = sp.cancel(sp.together(expr)).as_numer_denom()
    try:
        return sp.Poly(num, s), sp.Poly(den, s)
    except sp.PolynomialError:
        raise ValueError("expression is not rational in %s" % s) from None


def _floatCoeffs(poly, what):
    coeffs = poly.all_coeffs()
    try:
        return [float(c) for c in coeffs]
    except TypeError:
        raise ValueError(
            "%s has symbolic coefficients; substitute the parameters "
            "first, or use the bilinear method with laplace2z()" % what
            ) from None


def _zRational(numd, dend):
    """Rational in ``ini.z`` from coefficient lists in decreasing powers
    of z, both of the same length, normalised to a leading denominator
    coefficient of one."""
    z = ini.z
    a0 = float(dend[0])
    num = sp.Poly([sp.Float(float(c) / a0) for c in numd], z)
    den = sp.Poly([sp.Float(float(c) / a0) for c in dend], z)
    return num.as_expr() / den.as_expr()


def _bilinearWeights(n):
    """Integer weights of the bilinear transform s = 2 (z-1)/(z+1) of a
    polynomial of degree *n* in s, times (z+1)^n: row k holds the
    coefficients, decreasing powers of z, of 2^(n-k) (z-1)^(n-k) (z+1)^k,
    the image of s^(n-k)."""
    rows = []
    for k in range(n + 1):
        row = [2 ** (n - k)]
        for r in [1] * (n - k) + [-1] * k:          # times (z - r)
            row = [p - r * q for p, q in zip(row + [0], [0] + row)]
        rows.append(row)
    return rows


def _discretise(num, den, Ts, method):
    """z-domain coefficients ``(b, a)`` in powers of 1/z, a[0] = 1, of a
    proper section with float coefficient lists *num*, *den* in s.

    The section is first scaled to the sample period (s = s'/Ts, so that
    the coefficients are those of a system sampled at Ts = 1) and its
    numerator to order one, the factor being put back afterwards. The
    hold methods and the bilinear transform commute with time scaling,
    so the result is the same in exact arithmetic. In floating point it
    is not: a monic second-order lowpass at 80 kHz sampled at 5 ns has a
    denominator constant of 2.5e11 against a numerator of 1, and
    scipy's state-space route then returns a numerator of rounding
    noise (DC gain 4.45 instead of 1; zero at 1 ns). Found 2026-11-16 on
    a second-order loop filter sampled at 200 MHz.

    The bilinear transform, s = 2 (z-1)/(z+1) at Ts = 1, is computed
    numerically: numerator and denominator times (z+1)^n, n the order of
    the section. Each z coefficient is then a sum of the s coefficients
    times integer weights (:func:`_bilinearWeights`). For a section of
    order one or two every nonzero weight is a power of two. So every
    product is exact, and ``fsum`` rounds the exact sum once.

    The bilinear branch WAS a sympy substitution with ``cancel`` (up to
    6.4.8). REPLACED (Anton, 2026-11-22) by the exact sums. A filter
    update is 55-85x faster. Measured on 1707 sections (2026-11-23), the
    error against the exact transform is at most 1.2 eps of the largest
    coefficient of b or a (eps = 2.2e-16). The sympy path reached 1.7
    eps. New and old differ by at most 1.8 eps. The sympy ``cancel``
    also removed a pole and a zero that were equal, or nearly equal,
    after rounding. The section then came back below its order: a
    biquad with one or two coefficients, a first-order section with
    one. Examples: poles at 1e-9 of the sample rate over a double zero
    at the origin, a zero within 1e-9 (relative) of a pole, and a pole
    and zero that are equal in s. The Bilin and Biquad blocks of the
    system simulator refuse such a section. The exact sums keep every
    section at its order. A plain float sum was considered and
    REJECTED (2026-11-22): it saves 2 us per section, and its error is
    that of the sympy path.
    """
    # decreasing powers: den[k] multiplies s^(n-k), num[k] s^(m-k);
    # s = s'/Ts and the whole times Ts^n gives den[k] Ts^k, num[k] Ts^(n-m+k)
    n, m = len(den) - 1, len(num) - 1
    Ts = float(Ts)
    lead = den[0]
    den = [c / lead * Ts ** k for k, c in enumerate(den)]
    num = [c / lead * Ts ** (n - m + k) for k, c in enumerate(num)]
    scale = max(abs(c) for c in num) or 1.0
    num = [c / scale for c in num]
    if method in _BILINEAR:
        weights = _bilinearWeights(n)
        num = [0.0] * (n - m) + num          # num[k] multiplies s^(n-k)
        nb = [fsum(c * w[j] for c, w in zip(num, weights, strict=True))
              for j in range(n + 1)]
        da = [fsum(c * w[j] for c, w in zip(den, weights, strict=True))
              for j in range(n + 1)]
    else:
        from scipy import signal
        nb, da, _ = signal.cont2discrete((num, den), 1.0, method=method)
        nb, da = [float(c) for c in nb[0]], [float(c) for c in da]
    a0 = da[0]
    return [scale * c / a0 for c in nb], [c / a0 for c in da]


def _holdZ(num, den, Ts, method="zoh", dps=50):
    """The z-domain transfer in ``ini.z`` of the hold discretisation of the
    WHOLE transfer *num*/*den* (float coefficient lists in s, decreasing
    powers, proper), for the sample period *Ts*: "zoh", the input held over
    the period, or "foh", the input linear between the samples. These are
    the steps of the non-stationary filter of the system simulator
    (``SLiCAP.system.libs.floating._discretise``): the matrix exponential of the augmented
    matrix of the controllable canonical form, with the foh weights of
    scipy's ``cont2discrete``.

    The result is gain * prod(zero factors) / prod(pole factors): factors
    of first and second order with float coefficients, a conjugate pair in
    one factor. It is computed with *dps* digits: the step matrices, the
    transfer at n+1 points of the unit circle, its numerator by
    interpolation, the zeros, and the poles exp(p Ts) of the poles p in s.
    Only the coefficients of each factor are rounded to floats, and a factor
    of order two or less keeps its accuracy.

    One polynomial for the whole transfer, and factors from the eigenvalues
    of the float step matrix, were considered and REJECTED (Anton,
    2026-11-24). For an 8th-order Butterworth low-pass at 1e-3 of the
    sample rate the polynomial was 100 % wrong, and for a band-stop of
    order 4 with Q = 100 2000 %. The eigenvalue factors were 7e-4 off for
    the low-pass and useless for the band-stop. The float step itself, as
    the simulator runs it, was accurate: 3e-13 and 6e-6.
    """
    import mpmath as mp
    with mp.workdps(dps):
        a = [mp.mpf(float(c)) for c in den]
        while len(a) > 1 and a[0] == 0:
            a = a[1:]
        n = len(a) - 1
        b = [mp.mpf(float(c)) for c in num]
        b = [mp.mpf(0)] * (n + 1 - len(b)) + b       # proper: len(b) <= n + 1
        lead = a[0]
        a = [c / lead for c in a]
        b = [c / lead for c in b]
        if n == 0:
            return sp.Float(float(b[0]))
        T = mp.mpf(float(Ts))
        # controllable canonical form, as scipy's tf2ss
        A = mp.zeros(n, n)
        for j in range(n):
            A[0, j] = -a[j + 1]
        for i in range(1, n):
            A[i, i - 1] = 1
        C = mp.matrix([[b[j + 1] - b[0] * a[j + 1] for j in range(n)]])
        E = mp.zeros(n + 2, n + 2)
        for i in range(n):
            for j in range(n):
                E[i, j] = A[i, j] * T
        E[0, n] = T                                   # B = [1, 0, ..., 0]
        E[n, n + 1] = 1
        M = mp.expm(E)
        Ad = M[0:n, 0:n]
        g0 = M[0:n, n]
        g1 = M[0:n, n + 1]
        if method == "foh":
            Bd = g0 - g1 + Ad * g1
            Dd = b[0] + (C * g1)[0]
        else:
            Bd = g0
            Dd = b[0]
        zpoles = [mp.exp(p * T) for p in
                  mp.polyroots(a, maxsteps=1000, extraprec=4 * dps)]
        # the numerator N(z) = H(z) prod(z - p_z): a polynomial of degree n,
        # interpolated from n+1 points of the unit circle, half a step off
        # z = 1 and z = -1, where a pole may sit
        pts = [mp.expjpi(mp.mpf(2 * k + 1) / (n + 1)) for k in range(n + 1)]
        vals = []
        for w in pts:
            h = (C * mp.lu_solve(w * mp.eye(n) - Ad, Bd))[0] + Dd
            for zp in zpoles:
                h *= (w - zp)
            vals.append(h)
        coeffs = [mp.re(mp.fsum(v * w ** (-j) for v, w in zip(vals, pts)))
                  / (n + 1) for j in range(n + 1)]        # increasing powers
        big = max(abs(c) for c in coeffs)
        while len(coeffs) > 1 and abs(coeffs[-1]) <= big * mp.mpf(10) ** (-dps // 2):
            coeffs.pop()                              # zeros at infinity
        gain = coeffs[-1]
        zzeros = (mp.polyroots(coeffs[::-1], maxsteps=1000, extraprec=4 * dps)
                  if len(coeffs) > 1 else [])
        return _zFactors(gain, zzeros, zpoles, dps)


def _zFactors(gain, zeros, poles, dps=50):
    """gain * prod(z - zero) / prod(z - pole) in ``ini.z``, from roots
    computed with *dps* digits (mpmath): a real root gives a factor of
    order one, a conjugate pair one of order two. Only the coefficients of
    each factor are rounded to floats."""
    import mpmath as mp
    z = ini.z

    def factors(roots):
        out = sp.Integer(1)
        tol = mp.mpf(10) ** (-dps // 2)
        upper = []
        for r in roots:
            r = mp.mpc(r)
            if abs(mp.im(r)) <= tol * max(1, abs(r)):
                out *= (z - sp.Float(float(mp.re(r))))
            elif mp.im(r) > 0:
                upper.append(r)
        for r in upper:
            out *= (z ** 2 - sp.Float(float(2 * mp.re(r))) * z
                    + sp.Float(float(abs(r) ** 2)))
        return out

    return sp.Float(float(mp.re(gain))) * factors(zeros) / factors(poles)


def _bilinearZ(num, den, Ts, dps=50):
    """The bilinear transform, s = 2/Ts (z-1)/(z+1), of the numeric
    transfer *num*/*den* (float coefficient lists in s, decreasing powers;
    improper allowed) as a product of factors (:func:`_zFactors`). The roots
    r in s are found with *dps* digits and mapped exactly:
    s - r = (2/Ts - r) (z - (2/Ts + r)/(2/Ts - r)) / (z + 1). The degree
    difference gives factors (z + 1).

    The substitution in the whole transfer with ``cancel`` gave one
    polynomial and was REPLACED for numeric transfers (Anton, 2026-11-24):
    its float coefficients lose all accuracy for many poles close to z = 1.
    """
    import mpmath as mp
    with mp.workdps(dps):
        b = [mp.mpf(float(c)) for c in num]
        a = [mp.mpf(float(c)) for c in den]
        while len(b) > 1 and b[0] == 0:
            b = b[1:]
        while len(a) > 1 and a[0] == 0:
            a = a[1:]
        m, n = len(b) - 1, len(a) - 1
        k = 2 / mp.mpf(float(Ts))
        sz = mp.polyroots(b, maxsteps=1000, extraprec=4 * dps) if m > 0 else []
        sp_ = mp.polyroots(a, maxsteps=1000, extraprec=4 * dps) if n > 0 else []
        gain = b[0] / a[0]
        zeros, poles = [], []
        for r in sz:
            gain *= (k - r)
            zeros.append((k + r) / (k - r))
        for r in sp_:
            gain /= (k - r)
            poles.append((k + r) / (k - r))
        # (z + 1)^(n - m): zeros at -1 for a proper transfer, poles for an
        # improper one
        zeros += [mp.mpf(-1)] * max(n - m, 0)
        poles += [mp.mpf(-1)] * max(m - n, 0)
        return _zFactors(gain, zeros, poles, dps)


def _sectionsZ(sections):
    """z-domain transfer of a list of section dicts, as ``(expr per
    section)``."""
    out = []
    for sec in sections:
        order = len(sec["a"])
        numd = sec["b"] + [0.0] * (order - len(sec["b"]))
        out.append(_zRational(numd, sec["a"]))
    return out


def _numericRoots(coeffs):
    """Roots of a polynomial with float coefficients in decreasing powers,
    with the numerics of :func:`_poles_residues`: numpy's root finder on
    the coefficients scaled by their largest magnitude."""
    coeffs = np.asarray(coeffs, dtype=float)
    if len(coeffs) < 2:
        return []
    coeffs = coeffs / np.max(np.abs(coeffs))
    return [complex(r) for r in Polynomial(coeffs[::-1]).roots()]


def _pairPoles(rts):
    """Group the roots (a list of complex) into sections: a list of lists
    of 1 or 2 roots. Conjugate pairs together, real roots two at a time,
    a remaining real root alone. A section takes two poles whenever two
    are left (Specs 10.3.5: a real pair that turns complex at an update
    stays one section)."""
    rts = [complex(r) for r in rts]
    cplx = sorted([r for r in rts if abs(r.imag) > 0.0], key=lambda r: (r.real, abs(r.imag), r.imag))
    real = sorted([r for r in rts if r.imag == 0.0], key=lambda r: r.real)
    groups = []
    used = [False] * len(cplx)
    for i, r in enumerate(cplx):
        if used[i] or r.imag < 0:
            continue
        # its conjugate: the nearest unused root with negative imaginary part
        best, dist = None, None
        for j, q in enumerate(cplx):
            if used[j] or q.imag >= 0:
                continue
            dd = abs(q - r.conjugate())
            if dist is None or dd < dist:
                best, dist = j, dd
        if best is None:
            raise ValueError("complex pole without its conjugate: %s" % r)
        used[i] = used[best] = True
        groups.append([r, cplx[best]])
    for k in range(0, len(real) - 1, 2):
        groups.append([real[k], real[k + 1]])
    if len(real) % 2:
        groups.append([real[-1]])
    return groups


def _pairZeros(groups, zeros):
    """Assign the *zeros* (a list of complex) to the pole *groups* of
    :func:`_pairPoles`, taken in their order: per group a list of at
    most as many zeros as the group has poles.

    Slot by slot, a group takes the zero nearest to its first pole among
    the zeros that fit. A complex zero fits only an empty two-pole group,
    and brings its conjugate. A real zero fits a one-pole group and the
    second slot of a two-pole group. It fits an empty two-pole group only
    while the later two-pole groups can still hold the complex pairs
    that are left. With no more zeros than poles every zero finds a slot.

    The pairing WAS a loop of as many picks as the group has poles (up
    to 6.4.8). FIXED (Anton, 2026-11-22). After a complex pair the loop
    picked once more, so a two-pole group could take three zeros. With
    the bilinear method that section had 4 coefficients and its own
    z-pole at -1, on the unit circle. :func:`coeffs2sections` raised
    nothing, and the Biquad block of the system simulator refused the
    section. The hold methods refused it at once. Other designs raised:
    a complex zero picked for the last free slot lost its conjugate.
    This hit every design with two or more complex zero pairs:
    elliptic and inverse-Chebyshev designs, notch cascades, and the
    band-stop and all-pass designs of :func:`filterFunc`. It also hit
    most designs with one complex zero pair among other zeros. The
    Bessel band-stop of :func:`filterFunc` was a different defect, of
    that function: degree n(n+1) instead of 2n. FIXED there (2026-11-23).

    The loop fix "while len(mine) < len(grp)" was considered and
    REJECTED (2026-11-22): incomplete. A group that takes a real zero
    first and then meets a complex zero still fails. Wherever the old
    loop gave proper sections, this function makes the same choices
    (checked on 7306 realisations, 2026-11-23).
    """
    zlist = list(zeros)
    pairs = sum(1 for zr in zlist if zr.imag > 0.0)     # complex pairs left
    later = sum(1 for grp in groups if len(grp) == 2)   # two-pole groups ahead
    picked = []
    for grp in groups:
        p0 = grp[0]
        if len(grp) == 2:
            later -= 1
        mine = []
        while len(mine) < len(grp):
            empty = len(grp) == 2 and not mine
            fits = [k for k, zr in enumerate(zlist)
                    if (abs(zr.imag) > 0.0 and empty)
                    or (abs(zr.imag) == 0.0 and (not empty or pairs <= later))]
            if not fits:
                break
            j = min(fits, key=lambda k: abs(zlist[k] - p0))
            zr = zlist.pop(j)
            mine.append(zr)
            if abs(zr.imag) > 0.0:
                # take its conjugate along
                jj = min(range(len(zlist)),
                         key=lambda k: abs(zlist[k] - zr.conjugate()))
                mine.append(zlist.pop(jj))
                pairs -= 1
        picked.append(mine)
    if zlist:
        raise ValueError("zeros left over after pairing: %s" % zlist)
    return picked


def _realPoly(roots, what="roots"):
    """Real coefficient list (decreasing powers) of prod (s - r). Refuses
    a group whose product is not real: at an update of a programmable
    filter a complex root tracked into a section without its conjugate
    (Specs 10.3.5)."""
    coeffs = np.poly(np.array(roots, dtype=complex)) if roots else np.array([1.0])
    scale = np.max(np.abs(coeffs)) or 1.0
    if np.max(np.abs(coeffs.imag)) > 1e-9 * scale:
        raise ValueError("the %s %s of a section are not a real pair: "
                         "the poles crossed between sections at an update"
                         % (what, roots))
    return [float(c.real) for c in coeffs]


def _qOf(group):
    """Pole quality of a section, for ordering: high Q first."""
    r = group[0]
    if abs(r.imag) == 0.0:
        return 0.5
    return abs(r) / (2.0 * abs(r.real)) if r.real != 0.0 else float("inf")


def _stripLeadingZeros(coeffs):
    """Float coefficient list without leading zeros: a parameter value
    that makes a leading coefficient zero lowers the degree (the pole
    count changes, which an update refuses)."""
    coeffs = [float(c) for c in coeffs]
    while len(coeffs) > 1 and coeffs[0] == 0.0:
        coeffs.pop(0)
    if not coeffs:
        coeffs = [0.0]
    return coeffs


def _track(roots, previous, what):
    """Assign the *roots* to the sections of an earlier realisation by
    continuity: *previous* is a list per section of the roots it held,
    the result is the same list structure filled with the nearest new
    roots. The count must not change (Specs 10.3.5: the structure is
    fixed at the start of the run, the values move)."""
    old = [(r, k, n) for k, grp in enumerate(previous) for n, r in enumerate(grp)]
    if len(old) != len(roots):
        raise ValueError(
            "the %s count changed from %d to %d: the structure of the "
            "filter is fixed at the start of the run" % (what, len(old),
                                                         len(roots)))
    groups = [[None] * len(grp) for grp in previous]
    left = list(roots)
    while old:
        best = min(((abs(r - o), i, j) for i, r in enumerate(left)
                    for j, (o, _, _) in enumerate(old)), key=lambda t: t[0])
        _, i, j = best
        _, k, n = old.pop(j)
        groups[k][n] = left.pop(i)           # the slot of the root it follows
    return groups


def coeffs2poleszeros(b, a, previous=None):
    """The poles and zeros of the proper rational transfer with float
    coefficient lists *b* (numerator) and *a* (denominator), decreasing
    powers of s, paired into first-order and second-order sections with
    real coefficients. This is the design part of a realisation: it
    does not know a sample period, a discretisation method or a number
    format.

    Poles and zeros are found numerically, the poles are paired and
    ordered by decreasing Q, and each pole group gets the nearest zeros it
    can hold (:func:`_pairZeros`). The overall gain is kept apart.

    With *previous*, the ``structure`` of an earlier result for the same
    design, the new poles and zeros are assigned to the earlier sections
    by continuity, nearest first, and the section order and the pairing
    are kept: this is the update of a programmable filter (Specs 10.3.5).
    A changed pole or zero count is refused.

    No sympy inside: this function runs at every parameter update of a
    programmable filter.

    :param b: numerator coefficients, decreasing powers of s
    :type b: list of float
    :param a: denominator coefficients, decreasing powers of s
    :type a: list of float
    :param previous: the ``structure`` of an earlier result
    :type previous: list or None
    :return: dictionary with keys

             - ``gain``: overall gain
             - ``structure``: per section ``{"poles": [...], "zeros":
               [...]}``, complex, a section has one or two poles
    :rtype: dict
    """
    b = _stripLeadingZeros(b)
    a = _stripLeadingZeros(a)
    if len(b) > len(a):
        raise ValueError(
            "improper transfer function: numerator degree %d above "
            "denominator degree %d. Make it proper (a series resistance "
            "with a capacitance, for example)." % (len(b) - 1, len(a) - 1))
    poles = _numericRoots(a)
    zeros = _numericRoots(b)
    if previous is None:
        groups = sorted(_pairPoles(poles), key=_qOf, reverse=True)
        picked = _pairZeros(groups, zeros)
    else:
        groups = _track(poles, [sec["poles"] for sec in previous], "pole")
        picked = _track(zeros, [sec["zeros"] for sec in previous], "zero")
    structure = []
    for grp, mine in zip(groups, picked):
        if len(mine) == 1 and abs(mine[0].imag) > 0.0:
            raise ValueError("cannot split a complex zero pair over "
                             "two first-order sections")
        structure.append({"poles": list(grp), "zeros": list(mine)})
    return {"gain": b[0] / a[0], "structure": structure}


def discretiseSections(structure, Ts, method="bilinear"):
    """The discrete-time sections of a ``structure`` of
    :func:`coeffs2poleszeros`: every section is discretised on its own with
    *method* for the sample period *Ts*, in floating point.

    :param structure: per section ``{"poles": [...], "zeros": [...]}``
    :type structure: list
    :param Ts: sample period [s]
    :type Ts: float
    :param method: "bilinear" (default), "zoh", "foh", ... as
                   :func:`laplace2z`
    :type method: str
    :return: per section ``{"kind": "biquad" | "bilin", "b": [...],
             "a": [1, ...]}`` in powers of 1/z
    :rtype: list of dict
    """
    sections = []
    for sec in structure:
        bs = _realPoly(sec["zeros"], "zeros")
        as_ = _realPoly(sec["poles"], "poles")
        bz, az = _discretise(bs, as_, float(Ts), method)
        kind = "biquad" if len(as_) == 3 else "bilin"
        sections.append({"kind": kind, "b": bz, "a": az})
    return sections


def coeffs2sections(b, a, Ts, method="bilinear", previous=None):
    """The numeric core of :func:`laplace2sections`: realises the proper
    rational transfer with float coefficient lists *b* (numerator) and
    *a* (denominator), decreasing powers of s, as a cascade of
    first-order and second-order sections sampled with *Ts*.

    The pairing of the poles and zeros is :func:`coeffs2poleszeros`, the
    discretisation of every section is :func:`discretiseSections`.

    :param b: numerator coefficients, decreasing powers of s
    :type b: list of float
    :param a: denominator coefficients, decreasing powers of s
    :type a: list of float
    :param Ts: sample period [s]
    :type Ts: float
    :param method: "bilinear" (default), "zoh", "foh", ... as
                   :func:`laplace2z`
    :type method: str
    :param previous: the ``structure`` of an earlier realisation
    :type previous: list or None
    :return: dictionary with keys

             - ``Ts``, ``method``
             - ``gain``: overall gain
             - ``sections``: list of ``{"kind": "biquad" | "bilin",
               "b": [...], "a": [1, ...]}`` in powers of 1/z
             - ``structure``: per section ``{"poles": [...], "zeros":
               [...]}``, complex, for the next update
    :rtype: dict
    """
    paired = coeffs2poleszeros(b, a, previous)
    return {"Ts": float(Ts), "method": method, "gain": paired["gain"],
            "sections": discretiseSections(paired["structure"], Ts, method),
            "structure": paired["structure"]}


def coeffs2taps(b, a, Ts, length):
    """The samples ``Ts * h(k Ts)``, k = 0 ... length-1, of the impulse
    response of the proper rational transfer with float coefficient
    lists *b*, *a* (decreasing powers of s), the direct term of a
    transfer with equal degrees added to the first sample. These are
    the taps of a FIR filter before windowing (``createFIR()``).

    Numeric throughout: the impulse-invariant discretisation of the
    strictly proper part, time-scaled as in :func:`_discretise`, driven
    by a unit sample. Equals the sampled inverse Laplace transform to
    rounding (checked 2026-11-17 against :func:`ilt` for orders 1, 2
    and 5), without sympy, so that a programmable FIR can update its
    taps during a run.

    :param b: numerator coefficients, decreasing powers of s
    :type b: list of float
    :param a: denominator coefficients, decreasing powers of s
    :type a: list of float
    :param Ts: sample period [s]
    :type Ts: float
    :param length: number of taps
    :type length: int
    :return: the taps
    :rtype: numpy.ndarray
    """
    from scipy import signal
    b = _stripLeadingZeros(b)
    a = _stripLeadingZeros(a)
    Ts, length = float(Ts), int(length)
    if length < 1:
        raise ValueError("length must be at least 1")
    if len(b) > len(a):
        raise ValueError(
            "improper transfer function: numerator degree %d above "
            "denominator degree %d has no impulse response"
            % (len(b) - 1, len(a) - 1))
    direct = 0.0
    if len(b) == len(a):
        direct = b[0] / a[0]
        b = [bi - direct * ai for bi, ai in zip(b, a)][1:]
    taps = np.zeros(length)
    if any(c != 0.0 for c in b):
        n, m = len(a) - 1, len(b) - 1
        lead = a[0]
        a2 = [c / lead * Ts ** k for k, c in enumerate(a)]
        b2 = [c / lead * Ts ** (n - m + k) for k, c in enumerate(b)]
        bz, az, _ = signal.cont2discrete((b2, a2), 1.0, method="impulse")
        unit = np.zeros(length)
        unit[0] = 1.0
        taps = signal.lfilter(bz[0], az, unit)
    taps[0] += direct
    return taps


def laplace2z(expr, Ts, method="bilinear"):
    """Returns the z-domain transfer function of a Laplace transfer
    function, sampled with period *Ts*.

    The bilinear method is a substitution, s = 2/Ts (z-1)/(z+1), and
    keeps symbolic parameters. The other methods ("zoh", "foh", "euler",
    "backward_diff", "impulse", those of scipy's ``cont2discrete``)
    need numeric coefficients and a proper transfer (numerator degree
    not above denominator degree).

    The variable of the result is ``ini.z``. Use :func:`z2fourier` for
    the frequency response and :func:`laplace2sections` for a
    realisation as first-order and second-order sections.

    For a NUMERIC transfer and sample period the bilinear, "zoh" and "foh"
    methods return a product of first-order and second-order factors,
    computed with 50 digits (:func:`_bilinearZ`, :func:`_holdZ`). One
    numerator and one denominator polynomial WAS returned. REPLACED (Anton,
    2026-11-24): with many poles close to z = 1, a filter at a low
    frequency compared with the sample rate, their float coefficients lose
    all accuracy (100 % for an 8th-order Butterworth low-pass at 1e-3 of
    the sample rate). A transfer with symbols keeps the bilinear
    substitution; the other scipy methods keep one polynomial.

    :param expr: Laplace transfer function, rational in ``ini.laplace``
    :type expr: sympy.Expr or str
    :param Ts: sample period [s]; a text may have a scale factor ("1u")
    :type Ts: float, str or sympy.Expr (bilinear only)
    :param method: conversion method, default "bilinear"
    :type method: str
    :return: transfer function in ``ini.z``
    :rtype: sympy.Expr
    """
    num, den = _laplaceRational(expr)
    s, z = ini.laplace, ini.z
    if isinstance(Ts, str):
        # scale factors as everywhere in SLiCAP, numbers stay floats (2026-11-23)
        Ts = _sympify(_replaceScaleFactors(Ts))
    try:
        b = [float(c) for c in num.all_coeffs()]
        a = [float(c) for c in den.all_coeffs()]
        T = float(Ts)
        numeric = True
    except TypeError:
        numeric = False
    if method in _BILINEAR:
        if numeric:
            return _bilinearZ(b, a, T)
        Hs = num.as_expr() / den.as_expr()
        Hz = Hs.subs(s, 2 / _sympify(Ts) * (z - 1) / (z + 1))
        return sp.cancel(sp.together(Hz))
    b = _floatCoeffs(num, "numerator")
    a = _floatCoeffs(den, "denominator")
    if len(b) > len(a):
        raise ValueError(
            "improper transfer function (numerator degree %d > denominator "
            "degree %d): method %r is not defined for it. Use the bilinear "
            "method, or make it proper (a series resistance with a "
            "capacitance, for example)." % (len(b) - 1, len(a) - 1, method))
    if method in ("zoh", "foh"):
        return _holdZ(b, a, float(Ts), method)
    bz, az = _discretise(b, a, float(Ts), method)
    return sp.cancel(_zRational(bz, az))


def laplace2sections(expr, Ts, method="bilinear"):
    """Realises a Laplace transfer function as a cascade of discrete-time
    first-order and second-order sections.

    The front end of :func:`coeffs2sections`, the numeric core: this
    function takes the expression to float coefficients, realises them
    and adds the z-domain transfer of the realisation as an expression.
    The poles and zeros are found with the root finder of :func:`ilt`,
    paired into sections with real coefficients, ordered by decreasing
    Q, each pole group with the nearest zeros it can hold, and every
    section is discretised on its own. The overall gain is kept apart.
    No section has more zeros than poles. A cascade
    of per-section conversions equals the conversion of the whole for
    the bilinear method and approximates it for the hold methods.
    Repeated poles give identical sections.

    The transfer must be proper (numerator degree not above the
    denominator degree) and its coefficients numeric.

    A PARALLEL form (partial fractions in s, one section per term) was
    built and REMOVED (Anton, 2026-11-16): a repeated conjugate pair
    has no second-order partial fraction, and filter design does not
    ask for it.

    :param expr: Laplace transfer function, rational in ``ini.laplace``
    :type expr: sympy.Expr or str
    :param Ts: sample period [s]
    :type Ts: float
    :param method: "bilinear" (default), "zoh", "foh", ... as
                   :func:`laplace2z`
    :type method: str
    :return: the dictionary of :func:`coeffs2sections` plus
             ``ztransfer``: the z-domain transfer of the realisation
             in ``ini.z``, the product of its sections (:func:`sectionsZ`)
    :rtype: dict
    """
    num, den = _laplaceRational(expr)
    b = _floatCoeffs(num, "numerator")
    a = _floatCoeffs(den, "denominator")
    result = coeffs2sections(b, a, Ts, method)
    result["ztransfer"] = sectionsZ(result["gain"], result["sections"])
    return result


def sectionsZ(gain, sections):
    """The z-domain transfer in ``ini.z`` of a realisation: *gain* times
    the product of the *sections* of :func:`coeffs2sections`, kept as a
    product of the sections, as the filter computes it.

    The product WAS cancelled and expanded into one numerator and one
    denominator polynomial. REPLACED (Anton, 2026-11-24): with many poles
    close to z = 1, a filter at a low frequency relative to the sample rate,
    the float coefficients of those polynomials lose all accuracy. An 8th
    order Butterworth low-pass at 1e-3 of the sample rate was 100 % wrong.
    Expanding exactly with rationals and rounding the coefficients to floats
    once was considered and REJECTED (2026-11-24): the same 100 %, even
    when those coefficients are evaluated with 60 digits. The loss is in
    the rounding of the expanded coefficients.
    """
    Hz = sp.Float(gain)
    for e in _sectionsZ(sections):
        Hz = Hz * e
    return Hz


def z2fourier(expr, Ts):
    """Returns the frequency response of a z-domain transfer function:
    ``ini.z`` is replaced with exp(2 pi j f Ts), f = ``ini.frequency`` in
    Hz, or with exp(j omega Ts) when ``ini.hz`` is False and
    ``ini.frequency`` is the angular frequency, as ``sweepData()`` takes
    it. It always assumed Hz until 2026-11-25.

    The result is a function of the frequency, for :func:`mag`,
    :func:`dB`, :func:`phase` and :func:`sampleExpr`.

    :param expr: transfer function in ``ini.z``
    :type expr: sympy.Expr or str
    :param Ts: sample period [s]; a text may have a scale factor ("1u")
    :type Ts: float, str or sympy.Expr
    :return: expression in ``ini.frequency``
    :rtype: sympy.Expr
    """
    expr = _checkExpression(expr)
    if isinstance(Ts, str):
        # scale factors as everywhere in SLiCAP, numbers stay floats (2026-11-23)
        Ts = _replaceScaleFactors(Ts)
    s = (2 * sp.pi * sp.I if ini.hz else sp.I) * ini.frequency
    return expr.subs(ini.z, sp.exp(s * _sympify(Ts)))


def _zFactorCoeffs(Hz):
    """``(gain, numerators, denominators, delay)`` of a numeric z-domain
    transfer kept as a product of factors (``sectionsZ()``, ``_holdZ()``):
    the float coefficients of every numerator and denominator polynomial
    in decreasing powers of z, and the delay in samples of the whole,
    the degree of the denominators minus that of the numerators. The
    factors are kept apart: expanded into one polynomial they lose their
    accuracy for poles close to z = 1 (2026-11-24). Raises ValueError for a
    symbol other than ``ini.z`` or an improper transfer."""
    z = ini.z
    gain, nums, dens = 1.0, [], []
    for factor in sp.Mul.make_args(sp.sympify(Hz)):
        others = factor.free_symbols - {z}
        if others:
            raise ValueError("the z-transfer has the symbols %s; give them "
                             "values" % ", ".join(sorted(str(v) for v in others)))
        if z not in factor.free_symbols:
            gain *= complex(sp.N(factor))
            continue
        num, den = sp.fraction(sp.together(factor))
        for poly, out in ((num, nums), (den, dens)):
            if z in poly.free_symbols:
                coeffs = sp.Poly(poly, z).all_coeffs()
                out.append(np.real_if_close(np.array([complex(c) for c in coeffs])))
            else:
                value = complex(sp.N(poly))
                gain = gain * value if out is nums else gain / value
    delay = sum(len(a) - 1 for a in dens) - sum(len(b) - 1 for b in nums)
    if delay < 0:
        raise ValueError("the z-transfer is improper: its numerator degree is "
                         "above its denominator degree")
    return np.real_if_close(gain), nums, dens, delay


def _zResponse(Hz, Ts, f):
    """The complex frequency response of the numeric z-transfer *Hz* with
    the sample period *Ts*: z = exp(j w Ts) at the frequencies *f* (Hz with
    ``ini.hz``, else rad/s), evaluated factor by factor."""
    f = np.asarray(f, dtype=float)
    zi = np.exp(1j * (2 * np.pi * f if ini.hz else f) * float(Ts))
    gain, nums, dens, _delay = _zFactorCoeffs(Hz)
    H = gain * np.ones_like(zi)
    for b in nums:
        H = H * np.polyval(b, zi)
    for a in dens:
        H = H / np.polyval(a, zi)
    return H


def _ztransfer(b, a):
    """Rational in ``ini.z`` for coefficients in powers of 1/z."""
    z = ini.z
    num = sum(sp.Float(bk) * z**(-k) for k, bk in enumerate(b))
    den = sum(sp.Float(ak) * z**(-k) for k, ak in enumerate(a))
    return sp.cancel(sp.together(num / den))


def _zFilter(Hz, x):
    """The output samples of the numeric z-transfer *Hz* for the input
    samples *x*, factor by factor, as a cascade of sections computes it: a
    numerator N(z) of degree m is z^m times a polynomial in 1/z, a
    denominator likewise, and the whole is delayed by the difference of
    the degrees."""
    from itertools import zip_longest
    from scipy.signal import lfilter
    gain, nums, dens, delay = _zFactorCoeffs(Hz)
    y = np.asarray(x, dtype=float)
    for b, a in zip_longest(nums, dens):
        if b is not None:
            y = lfilter(b, [1.0], y)
        if a is not None:
            y = lfilter([1.0], a, y)
    if delay:
        y = np.concatenate([np.zeros(min(delay, len(y))), y[:len(y) - delay]])
    return np.real_if_close(gain * y)


def nonPolyCoeffs(expr, var):
    """
    Returns a dictionary with coefficients of negative and positive powers
    of var.

    :param var: Variable of which the coefficients will be returned
    :type var: sympy.Symbol

    :return: Dict with key-value pairs:

             - key: order of the variable
             - value: coefficient of that order
    """
    error = True
    i = 0
    while error:
        try:
            p = sp.Poly(expr*var**i, var)
            error = False
        except sp.PolynomialError:
            i += 1
    coeffDict = {}
    coeffs = p.all_coeffs()
    coeffs.reverse()
    for j in range(len(coeffs)):
        coeffDict[j-i] = coeffs[j]
    return (coeffDict)

def ENG(number, scaleFactors=False):
    """
    Converts a number into a tuple with a number and exponent as power of 3 or 
    as scale factor.

    :param number: Anything representing a number
    :type mumber: str, int, float, sympy.Expr, sympy.Float

    :param scaleFactors: if 'True', scale factors 'y', 'z', 'a', 'f', 'p', 'n', 
                         'u', 'm', 'k', 'M', 'G', 'T', and 'P' will be returned
                         instead of exponents -24, -21, -18, -15, -12, -9, -6, 
                         -3, 3, 6, 9, 12, and 15, respectively.
    :type scaleFactors: Bool

    :return: number, exp
    :rtype: tuple:

            - number: int, float, or input type if conversion failed
            - exp: int, str (in case of scaleFactors == True), or None, 
              if conversion failed

    Example:

    >>> import SLiCAP as sl
    >>> import sympy as sp

    >>> sl.ini.disp # number of significant digits to be diplayed
        4

    >>> sl.ENG(sp.sqrt(sp.pi))
        (1.772, 0)

    >>> sl.ENG(1234567890)
        (1.234, 9)

    >>> sl.ENG(1234567890, scaleFactors=True)
        (1.234, 'G')

    >>> sl.ENG(1.234567890E-4)
        (123.4, -6)

    >>> sl.ENG(1.234567890E-4, scaleFactors=True)
        (123.4, 'u')

    """
    SCALEFACTORS = {-24: 'y', -21: 'z', -18: 'a', -15: 'f', -12: 'p', -9: 'n',
                    -6: 'u',  -3: 'm', +3: 'k', +6: 'M', +9: 'G', +12: 'T', +15: 'P'}
    exp = None
    try:
        if type(number) != float:
            number = float(number)
        absValue = np.abs(number)
        if absValue != 0:
            # Engineering exponent = largest multiple of 3 not exceeding log10.
            # floor() rounds correctly for both signs (int() truncated toward
            # zero, needing a -=3 hack that over-corrected exact powers of 1000,
            # e.g. 1n -> 1000e-12 instead of 1e-9). log10 is first rounded so
            # floating-point noise does not push a boundary value across a
            # power-of-1000 step; the precision tracks the display resolution
            # (ini.disp significant digits) so only values that are anyway
            # indistinguishable from the boundary at the shown precision snap.
            exp = int(np.floor(round(np.log10(absValue), ini.disp + 1)/3))*3
            number = number/(10**exp)
        number = str(number)
        if number[-1] == '.':
            number = number[:-1]
        number = eval(number)
        if scaleFactors:
            try:
                exp = SCALEFACTORS[exp]
            except KeyError:
                pass
    except:
        pass
    if exp == 0:
        exp = None
    return number, exp

def listStateSpace(ssResult):
    """
    Prints the state-space realization of a doStateSpace() result:
    dx/dt = A x + B u, y = C x + D u, followed by the vectors x (states),
    u (inputs), y (outputs) and the matrices A, B, C and D. Plain ASCII.

    :param ssResult: SLiCAP execution result of a doStateSpace() instruction.
    :type ssResult: SLiCAP.SLiCAPinstruction.instruction

    :return: None
    """
    ss = getattr(ssResult, "stateSpace", None)
    if ss is None:
        print("No state-space realization available.")
        return
    print("State-space realization: dx/dt = A x + B u, y = C x + D u")
    for name, obj in (("x", ss.x), ("u", ss.u), ("y", ss.y)):
        print("%s^T = %s" % (name, sp.pretty(roundN(obj).T, use_unicode=False)))
    for name, obj in (("A", ss.A), ("B", ss.B), ("C", ss.C), ("D", ss.D)):
        print("%s = " % name)
        print(sp.pretty(roundN(obj), use_unicode=False))
    return


def _isSymbolic(roots):
    """
    True if at least one of the poles or zeros has a free symbol.
    """
    for root in roots:
        if len(getattr(root, 'free_symbols', ())) != 0:
            return True
    return False

def _printSymbolicRoots(roots, prefix):
    """
    Pretty-prints symbolic poles (prefix 'p') or zeros (prefix 'z').
    """
    unit = 'Hz' if ini.hz else 'rad/s'
    number = 0
    for root in roots:
        number += 1
        if ini.hz:
            root = root/2/sp.pi
        print('{:}_{:} [{:}]:\n'.format(prefix, number, unit))
        print(sp.pretty(roundN(root), use_unicode=False))
        print()

def listPZ(pzResult):
    """
    Prints lists with poles and zeros. Numeric poles and zeros are printed as
    a table, symbolic ones are pretty-printed.

    :param pzResult: SLiCAP execution results of pole-zero analysis.
    :type pzResult: SLiCAPinstruction.instruction

    :return: None
    :rtype: NoneType
    """
    if pzResult.step == False:
        # Parameter stepping is not supported
        try:
            DCvalue = sp.simplify(pzResult.DCvalue)
            if len(getattr(DCvalue, 'free_symbols', ())) != 0:
                print('DC value of {:}:\n'.format(pzResult.gainType))
                print(sp.pretty(roundN(DCvalue), use_unicode=False))
            else:
                print('DC value of {:}: {:8.2e}'.format(
                    pzResult.gainType, float(DCvalue)))
        except:
            pass
        if pzResult.dataType == 'poles' or pzResult.dataType == 'pz':
            if len(pzResult.poles) != 0:
                print('\nPoles of ' + pzResult.gainType + ':\n')
                if _isSymbolic(pzResult.poles):
                    _printSymbolicRoots(pzResult.poles, 'p')
                else:
                    poles = pzResult.poles
                    if ini.hz:
                        print(" {:2} {:15} {:15} {:15} {:9}".format(
                            'n', 'Real part [Hz]', 'Imag part [Hz]', 'Frequency [Hz]', '   Q [-]'))
                    else:
                        print(" {:2} {:15} {:15} {:15} {:9}".format(
                            'n', 'Real   [rad/s]', 'Imag   [rad/s]', 'Freq.  [rad/s]', '   Q [-]'))
                    print("--  --------------  --------------  --------------  --------")
                    for i in range(len(poles)):
                        pole = poles[i]
                        if ini.hz:
                            pole = pole/2/np.pi
                        realPart  = np.real(pole)
                        imagPart  = np.imag(pole)
                        frequency = np.abs(pole)
                        if imagPart != 0:
                            Q = np.abs(frequency/2/realPart)
                            print("{:2} {:15.2e} {:15.2e} {:15.2e} {:9.2e}".format(
                                i, float(realPart), float(imagPart), float(frequency), Q))
                        else:
                            print("{:2} {:15.2e} {:15.2e} {:15.2e}".format(
                                i, float(realPart), 0.0, float(frequency)))
            else:
                print('\nFound no poles.')
        if pzResult.dataType == 'zeros' or pzResult.dataType == 'pz':
            if len(pzResult.zeros) != 0:
                print('\nZeros of ' + pzResult.gainType + ':\n')
                if _isSymbolic(pzResult.zeros):
                    _printSymbolicRoots(pzResult.zeros, 'z')
                else:
                    zeros = pzResult.zeros
                    if ini.hz:
                        print(" {:2} {:15} {:15} {:15} {:9}".format(
                            'n', 'Real part [Hz]', 'Imag part [Hz]', 'Frequency [Hz]', '   Q [-]'))
                    else:
                        print(" {:2} {:15} {:15} {:15} {:9}".format(
                            'n', 'Real   [rad/s]', 'Imag   [rad/s]', 'Freq.  [rad/s]', '   Q [-]'))
                    print("--  --------------  --------------  --------------  --------")
                    for i in range(len(zeros)):
                        zero = zeros[i]
                        if ini.hz:
                            zero = zero/2/np.pi
                        realPart  = np.real(zero)
                        imagPart  = np.imag(zero)
                        frequency = np.abs(zero)
                        if imagPart != 0:
                            Q = np.abs(frequency/2/realPart)
                            print("{:2} {:15.2e} {:15.2e} {:15.2e} {:9.2e}".format(
                                i, float(realPart), float(imagPart), float(frequency), Q))
                        else:
                            print("{:2} {:15.2e} {:15.2e} {:15.2e}".format(
                                i, float(realPart), 0.0, float(frequency)))
            else:
                print('\nFound no zeros.')
    else:
        print('\nlistPZ() does not support parameter stepping.')
    print('\n')
    return

def _integrate_all_coeffs(poly, x, x_lower, x_upper, doit=True, wf=1, 
                          method="auto", CDS=False, tau=None, 
                          points=1000, numeric=True):
    """
    """
    results = {}
    terms = zip(poly.coeffs(), poly.monoms())
    for coeff, (exp_1, exp_2) in terms:
        coeff = sp.factor(coeff)
        if doit and (len(coeff.atoms(sp.Symbol)) == 0 or coeff.atoms(sp.Symbol) == {x}):
            #coeff_func = sp.lambdify(x, coeff)
            #integral, error = quad(coeff_func, x_lower, x_upper)
            integral = _doVarNoiseData(coeff, numeric, method, CDS, tau, x_lower, x_upper, points, wf=wf)[0]
        else:
            try:
                if doit:
                    integral = sp.integrate(coeff, (x, x_lower, x_upper))
                else:
                    integral = sp.Integral(coeff, (x, x_lower, x_upper))
            except:
                raise NotImplementedError()
        results[(exp_1, exp_2)] = integral
    return results

def _integrateCoeffs2(func, variables, x, x_lower, x_upper, doit=True, 
                      wf=1, method="auto", CDS=False, tau=None, 
                      points=1000, numeric=True):
    # Find the highest order terms in the denominator
    numer, denom = func.as_numer_denom()
    poly_denom = sp.Poly(denom, variables[0], variables[1])
    max_degree = poly_denom.total_degree()
    for exponents in poly_denom.monoms():
        if sum(exponents) == max_degree:
            var0_order, var1_order = exponents    
    # Change the order to use sp.Poly 
    denom = sp.simplify(sp.expand(denom) /( variables[0]**var0_order * variables[1]**var1_order))  
    func = numer/denom
    poly = sp.Poly(func, variables[0], variables[1])
    # Integrate the polynomial coefficients numerically
    integratedCoeffs = _integrate_all_coeffs(
        poly, x, x_lower, x_upper, doit=doit, wf=wf, 
        method=method,         CDS=CDS, tau=tau, points=points, 
        numeric=numeric)
    return integratedCoeffs, exponents

def integrated_monomial_coeffs(expr, variables, x, x_lower, x_upper, doit=True, 
                               wf=1, method="auto", CDS=False, tau=None, 
                               points=1000, numeric=True):
    """
    Returns a dictionary with key-value pairs:

    - key: monomial of variables
    - coefficient of this monomial with x integrated over the range 
      x_lower ... x_upper. 

    If doit=True the integration will be performed, else integral operators 
    will be returned.

    :param expr: Sympy expression
    :type param: sympy.expr

    :param variables: List or tuple with variables  
                      (currently only two variables accepted)

    :type variables: list with sympy.Symbol objects

    :param x: integration variable
    :type x: sympy.Symbol

    :param x_lower: start value integration
    :type x_lower: sympy.Symbol, int or float

    :param x_upper: end value integration
    :type x_upper: sympy.Symbol, int or float

    :param doit: True/False; If True, the integration will be performed, 
                 else integral operators will be returned.
    :type doit: bool

    :return: Dictionary with key-value pairs:

             - key (sympy.Expr): monomial
             - value (sympy.Expr): integrated monomial coefficient

    :rtype: sympy.expr, int or float
    """

    if len(variables) == 2:
        integrated_coeffs, orders = _integrateCoeffs2(
            expr, variables, x, x_lower, x_upper, doit=doit, 
            wf=wf, method=method, CDS=CDS, tau=tau, 
            points=points, numeric=numeric)
    else:
        raise NotImplementedError(
            "Only two-variable monomials are implemented.")
    new_coeffs = {}
    for key in integrated_coeffs.keys():
        newkey = variables[0]**(key[0]-orders[0]) * \
            variables[1]**(key[1]-orders[1])
        new_coeffs[newkey] = integrated_coeffs[key]
    return new_coeffs

def integrate_monomial_coeffs(expr, variables, x, x_lower, x_upper, doit=True, 
                              wf=1, method="auto", CDS=False, tau=None, 
                              points=1000, numeric=True):
    """
    Returns expr in which x in coefficients of monomials of 
    variables are integrated over the range x_lower ... x_upper. If doit=True
    the integration will be performed, else integral operators will be returned.

    :param expr: Sympy expression
    :type param: sympy.expr

    :param variables: List or tuple with variables
                      (currently only two variables accepted)

    :type variables: list with sympy.Symbol objects

    :param x: integration variable
    :type x: sympy.Symbol

    :param x_lower: start value integration
    :type x_lower: sympy.Symbol, int or float

    :param x_upper: end value integration
    :type x_upper: sympy.Symbol, int or float

    :param doit: True/False; If True, the integration will be performed, 
                 else integral operators will be returned.
    :type doit: bool

    :param CDS: True if correlated double sampling is required, defaults to False
                If True parameter 'tau' must be given a nonzero finite value
                (can be symbolic). 
                If method=="log" a logarithmic frequency seep will be used from 
                the lowest frequency until the frequency of the first notch: 
                f=1/tau. Linear sweeping will be used for all other frequency 
                segments.
                The number of points per segment will be set to points.
                If type(points) == list, the method will be set to 'scipy'.
    :type CDS: Bool

    :param tau: CDS delay time
    :type tau: str, int, float, sp.Symbol
    
    :param method: Integration method, implemented methods are:
        
                   - "auto": automatic selection of integration method
                   - "symbolic": forces symbolic integration 
                   - "scipy": numeric integration using scipy.integrate.quad
                              CDS will use integration per section f=1/tau
                   - "log": numeric integration using numpy.trapezoid with a
                            logarithmic frequency sweep from f_min to f_max 
                            and the number of points (CDS: per section) set by points
                   - "lin": numeric integration using numpy.trapezoid with a
                            linear frequency sweep from fmin to fmax 
                            and the number of points (CDS: per section) set by points
                   - "list": numeric integration using numpy.trapezoid with frequency
                             points taken from points (CDS: switches method to 'scipy').
                     
                   Defaults to 'auto'
                   
    :type method: str
    
    :param points: Number of frequency points for integration for method="lin"
                   and method="log", or a list with points. Defaults to 0.
                   If type(points) == list f_min, and f_max will be ignored.
    :type points: int, list
    
    :param numeric: If True the result will be converted to numeric. 
                    Defaults to True
    :type numeric: Bool

    :return: Integration result
    :rtype: sympy.expr, int or float
    """
    integratedCoeffs = integrated_monomial_coeffs(
        expr, variables, x, x_lower, x_upper, doit=doit, 
                                      wf=wf, method=method, CDS=CDS, 
                                      tau=tau, points=points, numeric=True)
    integratedResult = sum(sp.Mul(key, integratedCoeffs[key], evaluate=doit)
                           for key in integratedCoeffs.keys())
    return integratedResult

# ---------------------------------------------------------------------
#  Units
# ---------------------------------------------------------------------
# One parser for unit strings, two renderers: LaTeX (formatters) and plain
# text (Matplotlib axis labels, GUI). Until 2026-09-12 units2TeX handed each
# token to the pytexit library, which turned 'V^2/Hz' into an xor operator
# and 'kOhm' into 'kOmega' (Anton). pytexit was REMOVED from the
# dependencies with this rewrite; it had no other user.
#
# Grammar (whitespace-insensitive, '*' and a space both multiply):
#     units   := product ('/' product)*        left to right, as in 'V/A/s'
#     product := factor (('*' | ' ') factor)*
#     factor  := '(' units ')' | 'sqrt' '(' units ')' | atom [('^' | '**') int]
#     atom    := number | [prefix] unit-name | any other identifier
# A name is looked up as a unit first, then as SI prefix + unit, so 'm' is
# the metre, 'mV' is a millivolt and 'Pa' is the pascal.

_UNIT_NAMES = ('V', 'A', 'W', 'Ohm', 'F', 'H', 'S', 'Hz', 's', 'm', 'g', 'kg',
               'K', 'J', 'C', 'N', 'Pa', 'T', 'Wb', 'rad', 'sr', 'deg', 'dB',
               'dBm', 'dBV', 'mol', 'cd', 'eV', 'min', 'h', 'ppm', 'LSB', 'bit',
               'Sa', 'sample', 'samples')
_UNIT_TEX = {'Ohm': '\\Omega', 'deg': '{}^{\\circ}'}
_UNIT_TXT = {'Ohm': 'Ω', 'deg': '°'}
_PREFIX_TEX = {'u': '\\mu '}
_PREFIX_TXT = {'u': 'µ'}
_SUPERSCRIPT = str.maketrans('0123456789-', '⁰¹²³⁴⁵⁶⁷⁸⁹⁻')

class _UnitAtom(object):
    """One factor of a unit expression: (prefix, name) with an integer
    exponent; 'sqrt' halves the exponent (kept as a flag)."""
    def __init__(self, prefix, name, exponent=1, root=False):
        self.prefix = prefix
        self.name = name
        self.exponent = exponent
        self.root = root

def _splitUnitName(token):
    if token in _UNIT_NAMES:
        return '', token
    if len(token) > 1 and token[0] in _SCALEFACTORS and token[1:] in _UNIT_NAMES:
        return token[0], token[1:]
    return '', token

def _tokenizeUnits(units):
    return re.findall(r'\*\*|[A-Za-z%]+|\d+|[()/^*\-]', units)

def _parseUnits(units):
    """Returns (numerator, denominator): two lists of _UnitAtom."""
    tokens = _tokenizeUnits(units)
    pos = [0]

    def peek():
        return tokens[pos[0]] if pos[0] < len(tokens) else None

    def take():
        pos[0] += 1
        return tokens[pos[0] - 1]

    def parse_units():
        num, den = parse_product()
        while peek() == '/':
            take()
            n2, d2 = parse_product()
            num, den = num + d2, den + n2
        return num, den

    def parse_product():
        num, den = parse_factor()
        while peek() is not None and peek() not in ('/', ')'):
            if peek() == '*':
                take()
            n2, d2 = parse_factor()
            num, den = num + n2, den + d2
        return num, den

    def parse_factor():
        tok = take()
        if tok == 'sqrt' and peek() == '(':
            take()
            num, den = parse_units()
            if peek() == ')':
                take()
            for atom in num + den:
                atom.root = True
            return num, den
        if tok == '(':
            num, den = parse_units()
            if peek() == ')':
                take()
        elif tok is None:
            return [], []
        else:
            prefix, name = _splitUnitName(tok)
            num, den = [_UnitAtom(prefix, name)], []
        if peek() in ('^', '**'):
            take()
            sign = 1
            if peek() == '-':
                take()
                sign = -1
            exponent = sign * int(take()) if (peek() or '').isdigit() else 1
            for atom in num + den:
                atom.exponent *= exponent
        return num, den

    num, den = parse_units()
    # Negative exponents move the atom to the other side of the fraction
    n2, d2 = [], []
    for atom in num:
        (d2 if atom.exponent < 0 else n2).append(atom)
    for atom in den:
        (n2 if atom.exponent < 0 else d2).append(atom)
    for atom in n2 + d2:
        atom.exponent = abs(atom.exponent)
    return n2, d2

def _renderAtom(atom, unitmap, prefixmap, tex):
    name = unitmap.get(atom.name, atom.name)
    text = prefixmap.get(atom.prefix, atom.prefix) + name
    if atom.exponent != 1:
        if atom.prefix:
            text = '(' + text + ')'      # (uV)^2, as engineers read it
        text += ('^{%d}' % atom.exponent) if tex else str(atom.exponent).translate(_SUPERSCRIPT)
    if atom.root:
        text = ('\\sqrt{%s}' % text) if tex else ('√' + text)
    return text

def _renderUnits(units, tex):
    if type(units) != str or units.strip() == '':
        return ''
    units = units.strip()
    if '\\' in units:
        return units                     # already LaTeX (formatter-internal)
    try:
        num, den = _parseUnits(units)
    except (ValueError, IndexError):
        return units
    unitmap, prefixmap = (_UNIT_TEX, _PREFIX_TEX) if tex else (_UNIT_TXT, _PREFIX_TXT)
    num = [a for a in num if a.name != '1']
    ntxt = [_renderAtom(a, unitmap, prefixmap, tex) for a in num]
    dtxt = [_renderAtom(a, unitmap, prefixmap, tex) for a in den]
    if tex:
        n = '\\,'.join(ntxt) if ntxt else '1'
        if dtxt:
            return '\\frac{%s}{%s}' % (n, '\\,'.join(dtxt))
        return n
    n = '·'.join(ntxt) if ntxt else '1'
    if dtxt:
        d = '·'.join(dtxt)
        return n + '/' + (('(%s)' % d) if len(dtxt) > 1 else d)
    return n

def units2TeX(units):
    """
    Returns units in LaTeX format, without opening and closing '$' and
    without ``\\mathrm``: the formatters add the wrapper.

    Prefixes and names are set upright by the caller's ``\\mathrm``; 'Ohm'
    becomes ``\\Omega``, the prefix 'u' becomes ``\\mu``, 'deg' a degree
    sign, exponents ('^' or '**') superscripts, '/' a ``\\frac``, and
    'sqrt(...)' a root. A string that already contains a backslash is
    returned unchanged.

    :param units: String representing an expression with units
    :type units: str

    :return: LaTeX code of 'units' without opening or closing tags.
    :rtype: str

    :example:

    >>> import SLiCAP as sl
    >>> sl.units2TeX('V^2/Hz')
    '\\\\frac{V^{2}}{Hz}'
    >>> sl.units2TeX('kOhm')
    'k\\\\Omega'
    >>> sl.units2TeX('uV/sqrt(Hz)')
    '\\\\frac{\\\\mu V}{\\\\sqrt{Hz}}'
    """
    return _renderUnits(units, tex=True)

def units2text(units):
    """
    Returns units as plain (Unicode) text for plot axis labels and GUI
    fields: the same grammar as :func:`units2TeX`, with Ohm as the ohm sign,
    the prefix 'u' as the micro sign, superscript digits for exponents and a
    root sign for 'sqrt'.

    :param units: String representing an expression with units
    :type units: str

    :return: units as text
    :rtype: str

    :example:

    >>> import SLiCAP as sl
    >>> sl.units2text('V^2/Hz')
    'V²/Hz'
    >>> sl.units2text('kOhm')
    'kΩ'
    """
    return _renderUnits(units, tex=False)

def filterFunc(f_char, f_type, f_order, f_low=None, f_high=None, ripple=1,
               f_c=None, B=None):
    """
    Returns a f_type prototype function based on a f_char polynomial:

    - f_char = butterworth
    - f_char = bessel
    - f_char = chebyshev1 # Chebyshev type 1 (passband ripple)

    - f_type = lp : low-pass,  requires f_high
    - f_type = hp : high-pass, requires f_low
    - f_type = bp : band-pass, requires f_low and f_high
    - f_type = bs : band-stop, requires f_low and f_high
    - f_type = ap : all-pass,  requires f_high

    The corners can also be given as one corner or centre frequency f_c
    and, for bp and bs, a bandwidth B (one definition for all types,
    Anton, 2026-11-18). f_c is the -3dB corner of lp, hp and ap, and the
    geometric centre of the band of bp and bs: f_c = sqrt(f_low*f_high),
    B = f_high - f_low, the width between the two -3dB points. B is
    positive for bp and bs alike: the lp-to-bs transform uses +Q = f_c/B.

    :param f_char: filter characteristic: Butterworth or Bessel
    :type f_char:  str

    :param f_type: filter type: lp, hp, bp, bs, ap
    :type f_type:  str

    :param f_order: order of the filter
    :type f_order:  str, int

    :param f_low:  low-frequency -3dB corner [Hz]
    :type f_low:   sympy.Symbol, float, int

    :param f_high: high-frequency -3dB corner [Hz]
    :type f_high:  sympy.Symbol, float, int

    :param ripple: pass-band ripple in [dB]
    :type ripple: int, float

    :param f_c: corner frequency (lp, hp, ap) or centre frequency (bp, bs)
                [Hz], instead of f_low and f_high
    :type f_c: sympy.Symbol, float, int, str

    :param B: bandwidth of bp and bs [Hz], with f_c
    :type B: sympy.Symbol, float, int, str

    :return: Filter prototype function (Laplace Transform)
    :rtype: sympy.Expr
    """
    f_char = f_char.lower()
    f_type = f_type.lower()
    f_order = int(f_order)
    # a corner given in SLiCAP notation ("10k") or as a name ("f_c") is
    # accepted like everywhere else (2026-11-18, the Transfer function
    # dialog writes them so); a name stays a symbol of the prototype
    f_low = _checkExpression(f_low) if isinstance(f_low, str) else f_low
    f_high = _checkExpression(f_high) if isinstance(f_high, str) else f_high
    ripple = _checkExpression(ripple) if isinstance(ripple, str) else ripple
    if f_c is not None:
        f_c = _checkExpression(f_c) if isinstance(f_c, str) else f_c
        if f_type in ("lp", "ap"):
            f_high = f_c
        elif f_type == "hp":
            f_low = f_c
        elif B is None:
            print("Error: missing B")
        else:
            # bp and bs use f_c and B as given (2026-11-23). Converting them
            # to f_low and f_high and back made f_c a nested radical
            # sqrt(f_low*f_high) that sp.simplify() does not reduce to f_c.
            B = _checkExpression(B) if isinstance(B, str) else B
    if f_char == "butterworth":
        proto = butterworthPoly(f_order)
    elif f_char == "bessel":
        proto = besselPoly(f_order)
    elif f_char == "chebyshev1":
        proto = chebyshev1Poly(f_order, ripple)
    if f_type == "lp":
        if f_high != None:
            proto = 1/proto.xreplace({ini.laplace: ini.laplace/(2*sp.pi*f_high)})
        else:
            print("Error: missing f_high")
    elif f_type == "hp":
        if f_low != None:
            proto = normalizeRational(sp.simplify(
                1/proto.xreplace({ini.laplace: 2*sp.pi*f_low/ini.laplace})))
        else:
            print("Error: missing f_low")
    elif f_type == "ap":
        if f_high != None:
            proto = proto.xreplace({ini.laplace: - ini.laplace})/proto
            proto = proto.xreplace({ini.laplace: ini.laplace/(2*sp.pi*f_high)})
        else:
            print("Error: missing f_high")
    else:
        if f_c is None and f_low is not None and f_high is not None:
            B = f_high - f_low
            f_c = sp.sqrt(f_low * f_high)
        if f_c is not None and B is not None:
            Q = f_c/B
            if f_type == "bp":
                proto = 1/proto.xreplace({ini.laplace: Q *
                                     (ini.laplace + 1/ini.laplace)})
                proto = normalizeRational(sp.simplify(
                    proto.xreplace({ini.laplace: ini.laplace/(2*sp.pi*f_c)})))
            elif f_type == "bs":
                # s --> s/(Q(s^2 + 1)) in P(s) = sum a_k s^k, written over
                # the common denominator (Q(s^2 + 1))^n. The direct form
                # 1/P(1/(Q(s + 1/s))) left common factors (s^2 + 1)^k that
                # sp.simplify() did not cancel for a float or nested-radical
                # Q: Bessel had degree n(n+1) instead of 2n, and a 0/0 at
                # f_c. The root finder split those clusters, and from order 3
                # coeffs2sections() returned z-poles outside the unit circle
                # (fixed 2026-11-23). This form has nothing to cancel. The
                # sp.simplify() of the direct form was REMOVED (2026-11-23):
                # on this form it gave the same result, 3x slower for a
                # Butterworth of order 7 and 8.
                s = ini.laplace
                a = sp.Poly(sp.expand(proto), s).all_coeffs()[::-1]
                n = len(a) - 1
                proto = (Q*(s**2 + 1))**n / sum(
                    a[k]*Q**(n - k)*s**k*(s**2 + 1)**(n - k) for k in range(n + 1))
                proto = normalizeRational(
                    proto.xreplace({ini.laplace: ini.laplace/(2*sp.pi*f_c)}))
        elif f_low is None:
            print("Error: missing f_low")
        else:
            print("Error: missing f_high")
    return proto

def sectionFunc(f_type, f_0, Q=None):
    """Returns the Laplace transfer function of one filter section: first
    order by type and corner frequency, second order by type, centre
    frequency and quality factor. The prototype of a section block
    (``Bilin``, ``Biquad``) and of a tunable filter: *f_0* and *Q* may be
    symbols (2026-11-18).

    First order (*Q* None), with p = s/(2 pi f_0):

    - lp: 1/(1 + p)
    - hp: p/(1 + p)
    - ap: (1 - p)/(1 + p)

    Second order, with D = 1 + p/Q + p^2:

    - lp: 1/D
    - hp: p^2/D
    - bp: (p/Q)/D, unity at f_0
    - bs: (1 + p^2)/D
    - ap: (1 - p/Q + p^2)/D

    :param f_type: "lp", "hp", "bp", "bs" or "ap" ("bp" and "bs" need *Q*)
    :type f_type: str
    :param f_0: corner (first order) or centre (second order) frequency [Hz]
    :type f_0: float, int, sympy.Symbol, str
    :param Q: quality factor of a second-order section, None for first order
    :type Q: float, int, sympy.Symbol, str, None
    :return: transfer function in ``ini.laplace``
    :rtype: sympy.Expr
    """
    f_type = str(f_type).lower()
    p = ini.laplace / (2 * sp.pi * _checkExpression(f_0))
    if Q is None:
        forms = {"lp": 1 / (1 + p), "hp": p / (1 + p), "ap": (1 - p) / (1 + p)}
        if f_type not in forms:
            raise ValueError("sectionFunc: a first-order section is lp, hp or "
                             "ap, not %r (bp and bs need Q)" % f_type)
        return forms[f_type]
    q = _checkExpression(Q)
    den = 1 + p / q + p ** 2
    forms = {"lp": 1 / den, "hp": p ** 2 / den, "bp": (p / q) / den,
             "bs": (1 + p ** 2) / den, "ap": (1 - p / q + p ** 2) / den}
    if f_type not in forms:
        raise ValueError("sectionFunc: f_type must be lp, hp, bp, bs or ap, "
                         "not %r" % f_type)
    return forms[f_type]


def transferFunc(expr):
    """Returns the transfer function typed as text in SLiCAP notation, as a
    sympy expression in ``ini.laplace``: the way to put a known transfer
    into the design data without a circuit (2026-11-18).

    :param expr: the transfer function, e.g. ``"1/(1 + s*T)"`` or
                 ``"1/(1 + s/(2*pi*10k))"``
    :type expr: str, sympy.Expr
    :return: transfer function in ``ini.laplace``
    :rtype: sympy.Expr
    """
    return _checkExpression(expr)


def DIN_A(f_0=1000):
    """
    Returns DIN_A frequency weighting function (audio), normalized at f=f_0

    See WiKi R_A(f): https://en.wikipedia.org/wiki/A-weighting

    :param f_0: Normalization frequency (frequency at which the weight = 1),
                defaults to 1kHz
    :type f_0: float, int, sympy.Symbol

    :return: R_A(f): Weighting function, argument = ini.frequency
    :rtype: sympy.Expr
    """
    f = ini.frequency
    DIN_A = 12194**2*f**4/((f**2+20.6**2)*(f**2+12194**2)
                           * sp.sqrt((f**2+107.7**2)*(f**2+737.9**2)))
    # normalized the weighting function w.r.t. 1kHz
    return float2rational(DIN_A / DIN_A.xreplace({f: f_0}))

# =============================================================================
# Public signal-processing helpers — type-dispatching (numpy or sympy input)
# =============================================================================

def mag(data, f=None):
    """
    Magnitude of data.

    - numpy array (AC result or noise ASD): returns ``np.abs(data)``.
      Works element-wise on 2D stepped results (shape n_steps × n_sweep).
    - sympy Laplace expression: evaluates ``|H(j·2π·f)|`` at the frequencies
      in *f*.

    :param data: Complex numpy array or sympy Laplace expression.
    :type data: numpy.ndarray, sympy.Expr

    :param f: Frequency array [Hz], required when *data* is a sympy expression.
    :type f: list, numpy.ndarray, NoneType

    :return: Magnitude.
    :rtype: numpy.ndarray, list
    """
    if isinstance(data, np.ndarray):
        return np.abs(data)
    return _magFunc_f(data, f)


def dB(data, f=None, power=False):
    """
    Decibel value of data.

    - numpy array:

      - *power* = ``False`` (default): ``20·log₁₀|data|``.
        Use for complex amplitudes (AC voltages/currents) and noise amplitude
        spectral densities (V/√Hz, A/√Hz).
      - *power* = ``True``: ``10·log₁₀|data|``.
        Use for noise **power** spectral densities (V²/Hz, A²/Hz).

      Note: ``dB(np.sqrt(S_psd))`` and ``dB(S_psd, power=True)`` give identical
      results because ``20·log₁₀(√x) = 10·log₁₀(x)``.

      Works element-wise on 2D stepped results (shape n_steps × n_sweep).

    - sympy Laplace expression: always uses ``20·log₁₀|H(j·2π·f)|``
      in *f*; the *power* flag is ignored.

    :param data: Complex numpy array or sympy Laplace expression.
    :type data: numpy.ndarray, sympy.Expr

    :param f: Frequency array [Hz], required when *data* is a sympy expression.
    :type f: list, numpy.ndarray, NoneType

    :param power: Set ``True`` when *data* is a power spectral density (V²/Hz).
                  Defaults to ``False``.
    :type power: bool

    :return: dB values.
    :rtype: numpy.ndarray, list
    """
    if isinstance(data, np.ndarray):
        factor = 10 if power else 20
        return factor * np.log10(np.abs(data))
    return _dB_magFunc_f(data, f)


def phase(data, f=None, deg=True):
    """
    Phase angle of data.

    - numpy array: unwrapped phase along the last axis (``axis=-1``), so 2D
      stepped results (shape n_steps × n_sweep) are handled row-wise.
      Returns degrees when *deg* is ``True`` (default), radians otherwise.
    - sympy Laplace expression: evaluates ``∠H(j·2π·f)`` at *f* via
      in *f* (always returns degrees when ``ini.hz`` is True).

    :param data: Complex numpy array or sympy Laplace expression.
    :type data: numpy.ndarray, sympy.Expr

    :param f: Frequency array [Hz], required when *data* is a sympy expression.
    :type f: list, numpy.ndarray, NoneType

    :param deg: Return degrees (True, default) or radians (False).
                Ignored for sympy input.
    :type deg: bool

    :return: Phase angle.
    :rtype: numpy.ndarray, list
    """
    if isinstance(data, np.ndarray):
        ph = np.unwrap(np.angle(data, deg=False), axis=-1)
        return np.degrees(ph) if deg else ph
    return _phaseFunc_f(data, f)


def delay(data, f):
    """
    Group delay of data.

    - numpy array: ``-d(phase)/d(ω)`` computed via ``np.gradient`` along
      ``axis=-1``. Works on 2D stepped results (shape n_steps × n_sweep).
    - sympy Laplace expression: evaluated numerically in *f*.

    :param data: Complex numpy array or sympy Laplace expression.
    :type data: numpy.ndarray, sympy.Expr

    :param f: Frequency array [Hz].
    :type f: list, numpy.ndarray

    :return: Group delay [s].
    :rtype: numpy.ndarray, list
    """
    if isinstance(data, np.ndarray):
        return groupDelay(f, np.real(data), np.imag(data), Hz=ini.hz)
    return _delayFunc_f(data, f)


# =============================================================================
# Goal functions — pure numpy, no sympy analogue
# =============================================================================

def YatX(y, x, x0):
    """
    Interpolate *y* at *x* = *x0*.

    For 2D arrays (stepped results, shape n_steps × n_sweep) the interpolation
    is applied row-wise along the last axis and a 1D array of length n_steps is
    returned.

    :param y: Data array (1D or 2D).
    :type y: list, numpy.ndarray

    :param x: X-axis values (1D, same length as the last axis of *y*).
    :type x: list, numpy.ndarray

    :param x0: X value at which to interpolate.
    :type x0: float, int

    :return: Interpolated value(s).
    :rtype: float, numpy.ndarray
    """
    y, x = np.asarray(y, dtype=float), np.asarray(x, dtype=float)
    if y.ndim == 1:
        return float(np.interp(x0, x, y))
    return np.array([float(np.interp(x0, x, row)) for row in y])


def XatNthY(x, y, y0, n=1):
    """
    Find the *n*-th x value where *y* crosses *y0* (linear interpolation at
    the crossing point).

    :param x: X-axis values (1D).
    :type x: list, numpy.ndarray

    :param y: Data values (1D, same length as *x*).
    :type y: list, numpy.ndarray

    :param y0: Target y value (crossing level).
    :type y0: float, int

    :param n: Which crossing to return (1 = first, 2 = second, …).
              Defaults to 1.
    :type n: int

    :return: Interpolated x at the *n*-th crossing, or ``None`` if fewer
             than *n* crossings are found.
    :rtype: float, NoneType
    """
    x      = np.asarray(x, dtype=float)
    shifted = np.asarray(y, dtype=float) - y0
    idx    = np.where(np.diff(np.sign(shifted)))[0]
    if len(idx) < n:
        return None
    i = idx[n - 1]
    return float(x[i] - shifted[i] * (x[i + 1] - x[i]) / (shifted[i + 1] - shifted[i]))


def RMS(y, x=None):
    """
    RMS value of *y*.

    - With *x*: ``sqrt(trapezoid(y², x) / (x[-1] - x[0]))`` — proper
      time- or frequency-domain average.
    - Without *x*: ``sqrt(mean(y²))`` — RMS over the available samples.

    The operation is applied along ``axis=-1`` so 2D stepped results
    (shape n_steps × n_sweep) return a 1D array of length n_steps.

    :param y: Data values.
    :type y: list, numpy.ndarray

    :param x: X-axis values (same length as last axis of *y*). Defaults to None.
    :type x: list, numpy.ndarray, NoneType

    :return: RMS value(s).
    :rtype: float, numpy.ndarray
    """
    y = np.asarray(y, dtype=float)
    if x is None:
        return np.sqrt(np.mean(y ** 2, axis=-1))
    x = np.asarray(x, dtype=float)
    return np.sqrt(np.trapezoid(y ** 2, x, axis=-1) / (x[-1] - x[0]))


def SUM(y, x=None):
    """
    Sum or integral of *y*.

    - With *x*: trapezoid integration along ``axis=-1``.
    - Without *x*: plain ``numpy.sum`` along ``axis=-1``.

    :param y: Data values.
    :type y: list, numpy.ndarray

    :param x: X-axis values. Defaults to None.
    :type x: list, numpy.ndarray, NoneType

    :return: Sum or integral.
    :rtype: float, numpy.ndarray
    """
    y = np.asarray(y, dtype=float)
    if x is None:
        return np.sum(y, axis=-1)
    return np.trapezoid(y, np.asarray(x, dtype=float), axis=-1)


class WeightingFilter(object):
    """
    Single noise weighting filter for use with noiseWeighting().

    Supported filter types (f_type):

    - "lp"     : low-pass,  requires char, f_c, order
    - "hp"     : high-pass, requires char, f_c, order
    - "ap"     : all-pass,  requires char, f_c, order
    - "bp"     : band-pass, requires char, f_c, B, order
    - "bs"     : band-stop, requires char, f_c, B, order
    - "custom" : arbitrary, requires expr (sympy expression in ini.laplace)

    Supported filter characteristics (char):

    - "butterworth"
    - "bessel"
    - "chebyshev1"

    :param f_type: Filter type string (see above).
    :type f_type: str

    :param char: Filter characteristic (butterworth / bessel / chebyshev1).
    :type char: str, NoneType

    :param f_c: Corner frequency [Hz].
    :type f_c: float, int, NoneType

    :param B: Bandwidth [Hz] (band-pass / band-stop only).
    :type B: float, int, NoneType

    :param order: Filter order.
    :type order: int, NoneType

    :param ripple: Pass-band ripple [dB] (chebyshev1 only).
    :type ripple: float, NoneType

    :param expr: Custom sympy expression in ini.laplace (custom type only).
    :type expr: sympy.Expr, str, NoneType
    """
    def __init__(self, f_type, char=None, f_c=None, B=None,
                 order=None, ripple=None, expr=None):
        self.f_type  = f_type
        self.char    = char
        self.f_c     = f_c
        self.B       = B
        self.order   = order
        self.ripple  = ripple
        self.expr    = expr
        self.errors  = False

    def create_expr(self):
        """
        Build self.expr as a Laplace-domain transfer function.

        :return: True if successful, False on error.
        :rtype: bool
        """
        CHARS = ["butterworth", "bessel", "chebyshev1"]
        TYPES = ["lp", "hp", "ap", "bp", "bs", "custom"]
        self.errors = False
        try:
            self.f_type = self.f_type.lower()
        except Exception:
            print("WeightingFilter: unknown filter type.")
            self.errors = True
        if self.f_type not in TYPES:
            print("WeightingFilter: unknown filter type '{}'.".format(self.f_type))
            self.errors = True
        elif self.f_type == "custom":
            try:
                self.expr = _sympify(self.expr)
            except sp.SympifyError:
                print("WeightingFilter: error in custom expression.")
                self.errors = True
        else:
            try:
                self.char = self.char.lower()
                if self.char not in CHARS:
                    print("WeightingFilter: unknown filter characteristic '{}'.".format(self.char))
                    self.errors = True
            except Exception:
                print("WeightingFilter: missing or invalid filter characteristic.")
                self.errors = True
            try:
                self.f_c = float(self.f_c)
                if self.f_c <= 0:
                    print("WeightingFilter: f_c must be > 0.")
                    self.errors = True
                if self.f_type in ("lp", "ap"):
                    f_h, f_l = self.f_c, None
                elif self.f_type == "hp":
                    f_l, f_h = self.f_c, None
                else:
                    f_h, f_l = None, None
            except (TypeError, ValueError):
                print("WeightingFilter: missing or invalid f_c.")
                self.errors = True
            try:
                self.order = int(self.order)
                if self.order <= 0:
                    print("WeightingFilter: order must be > 0.")
                    self.errors = True
            except (TypeError, ValueError):
                print("WeightingFilter: missing or invalid order.")
                self.errors = True
            if self.f_type in ("bp", "bs"):
                try:
                    self.B = float(self.B)
                    if self.B <= 0:
                        print("WeightingFilter: bandwidth B must be > 0.")
                        self.errors = True
                    elif self.B > self.f_c:
                        print("WeightingFilter: B must be < f_c. Use cascaded lp/hp instead.")
                        self.errors = True
                    else:
                        _fl = sp.Symbol("f_low", positive=True)
                        f_l = sp.solve(_fl * self.B + _fl**2 - self.f_c**2, _fl)[0]
                        f_h = f_l + self.B
                except (TypeError, ValueError):
                    print("WeightingFilter: missing or invalid bandwidth B.")
                    self.errors = True
            if self.char == "chebyshev1":
                try:
                    self.ripple = float(self.ripple)
                    if self.ripple <= 0:
                        print("WeightingFilter: ripple must be > 0.")
                        self.errors = True
                except (TypeError, ValueError):
                    print("WeightingFilter: missing or invalid ripple.")
                    self.errors = True
            if not self.errors:
                num, den = filterFunc(self.char, self.f_type, self.order,
                                      f_high=f_h, f_low=f_l,
                                      ripple=self.ripple).as_numer_denom()
                self.expr = sp.expand(num) / sp.expand(den)
        return not self.errors


def noiseWeighting(filters_dict):
    r"""
    Build the combined squared-magnitude noise weighting function from a dict
    of cascaded weighting filters.

    The result is a sympy expression in ini.frequency that evaluates to
    \|H_1(f)\|^2 * \|H_2(f)\|^2 * ... for all cascaded filters. Pass this to
    weightedRMS() to integrate a NGspice noise spectrum with weighting.

    Supported filter-dict keys:

    - "din_a"  : DIN A audio weighting, no sub-parameters needed ({})
    - "cds"    : Correlated Double Sampling; requires {"tau": <value>}
    - "lp","hp","ap","bp","bs" : see WeightingFilter; sub-dict is its kwargs
    - "custom" : see WeightingFilter; sub-dict must contain {"expr": <expr>}

    Example::

        wf = noiseWeighting({
            "din_a": {},
            "hp"   : {"char": "Butterworth", "f_c": 20, "order": 2},
        })

    :param filters_dict: Mapping of filter-type key to parameter dict.
    :type filters_dict: dict

    :return: Squared magnitude of cascaded filters as a sympy expression in
             ini.frequency. Returns 1 if filters_dict is empty.
    :rtype: sympy.Expr
    """
    f = ini.frequency
    sq_mag_wf = sp.Integer(1)
    for key, params in filters_dict.items():
        key_lower = key.lower()
        imag_part = sp.Integer(0)
        if key_lower == "cds":
            par = {k.lower(): v for k, v in params.items()}
            tau = par.get("tau")
            if tau is None:
                print("noiseWeighting: CDS filter requires 'tau' parameter.")
                continue
            real_part = 2 * sp.sin(sp.pi * f * tau)
        elif key_lower == "din_a":
            real_part = DIN_A()
        else:
            par = {k.lower(): v for k, v in params.items()}
            fi = WeightingFilter(key_lower,
                                 char=par.get("char"),
                                 f_c=par.get("f_c"),
                                 B=par.get("b"),
                                 order=par.get("order"),
                                 ripple=par.get("ripple"),
                                 expr=par.get("expr"))
            if not fi.create_expr():
                print("noiseWeighting: skipping invalid filter '{}'.".format(key))
                continue
            expr = sp.N(fi.expr.subs(ini.laplace, 2 * sp.I * sp.pi * f))
            real_part, imag_part = expr.as_real_imag()
        sq_mag_wf = sq_mag_wf * (real_part**2 + imag_part**2)
    return sq_mag_wf


def weightedRMS(spectrum, frequencies, sq_mag_wf=1):
    """
    Apply a noise weighting filter to a numpy noise power spectrum and return
    unweighted and weighted RMS values.

    The weighting is applied outside NGspice: NGspice computes the raw noise
    power spectral density; this function multiplies it by the squared
    magnitude of the weighting filter(s) and integrates.

    :param spectrum: 1D numpy array of noise power spectral density (V^2/Hz
                     or A^2/Hz) as returned by a NGspice noise analysis.
    :type spectrum: numpy.ndarray

    :param frequencies: 1D numpy array of frequency points corresponding to
                        spectrum.
    :type frequencies: numpy.ndarray

    :param sq_mag_wf: Squared magnitude of the weighting filter as a sympy
                      expression in ini.frequency, as returned by
                      noiseWeighting(). Pass 1 (default) for unweighted RMS.
    :type sq_mag_wf: sympy.Expr, int, float

    :return: Tuple (rms_unweighted, rms_weighted, weighted_spectrum) where:

             - rms_unweighted   : float — RMS of the unweighted spectrum
             - rms_weighted     : float — RMS of the weighted spectrum
             - weighted_spectrum : numpy.ndarray — weighted noise PSD (same
               units as spectrum)

    :rtype: tuple
    """
    spectrum    = np.array(spectrum, dtype=float)
    frequencies = np.array(frequencies, dtype=float)
    if sq_mag_wf == 1:
        mag_sq = np.ones_like(frequencies)
    else:
        mag_sq = sp.lambdify(ini.frequency, sp.N(sq_mag_wf),
                             modules='numpy')(frequencies)
    w_spectrum = mag_sq * spectrum
    rms_u = float(np.sqrt(np.trapezoid(spectrum,   frequencies)))
    rms_w = float(np.sqrt(np.trapezoid(w_spectrum, frequencies)))
    return rms_u, rms_w, w_spectrum

def groupDelay(frequency, realPart, imagPart, Hz=True):
    """
    Returns the group delay of a sampled complex frequency response:

    .. math::

        \\tau_g = -\\frac{ d \\varphi }{ d \\omega }

    where the phase :math:`\\varphi` (radians) is obtained from the real
    and imaginary parts and unwrapped before differentiation, and
    :math:`\\omega` is the radian frequency. The finite-difference
    derivative shortens the array by one point; the last point is
    duplicated so the returned array has the same length as *frequency*.

    :param frequency: Frequency values, in Hz (Hz=True, default) or in
                      rad/s (Hz=False). Must be monotonic.
    :type frequency: list, numpy.ndarray

    :param realPart: Real part of the response at each frequency.
    :type realPart: list, numpy.ndarray

    :param imagPart: Imaginary part of the response at each frequency.
    :type imagPart: list, numpy.ndarray

    :param Hz: True if *frequency* is in Hz; the values are then multiplied
               with :math:`2 \\pi` before differentiation. Defaults to True.
    :type Hz: bool

    :return: Group delay in seconds at each frequency; same length as
             *frequency*.
    :rtype: numpy.ndarray
    """
    f  = np.asarray(frequency, dtype=float)
    re = np.asarray(realPart, dtype=float)
    im = np.asarray(imagPart, dtype=float)
    if len(f) < 2:
        return np.zeros_like(f)
    w   = 2*np.pi*f if Hz else f
    phi = np.unwrap(np.arctan2(im, re), axis=-1)
    # np.gradient, NOT np.diff (Anton, 2026-08-01): a difference quotient
    # belongs BETWEEN two samples, so np.diff shortens the array and the old
    # code duplicated the last point to hide it. np.gradient returns a value
    # AT every sample - central differences inside, one-sided at the ends -
    # and stays second-order accurate on the NON-UNIFORM grid of a decade
    # sweep, which is what SLiCAP sweeps look like.
    return -np.gradient(phi, w, axis=-1)

def goal_rms(x, y):
    """RMS of *y* integrated over *x*: ``sqrt(trapz(y², x) / (x[-1] - x[0]))``.

    Suitable as a ``goal_fn`` argument to
    :func:`~SLiCAP.SLiCAPngspice.ngspice_instr2traces` (or
    :func:`~SLiCAP.SLiCAPngspice.ngspice_dict2traces`).

    :param x: 1-D sweep-axis array.
    :type x: numpy.ndarray
    :param y: 1-D signal array (already post-processed by *trace_type*).
    :type y: numpy.ndarray
    :return: RMS value.
    :rtype: float
    """
    x = np.asarray(x, dtype=float)
    y = np.real(np.asarray(y, dtype=float))
    return float(np.sqrt(np.trapezoid(y * y, x) / (x[-1] - x[0])))

def goal_mean(x, y):
    """Mean of *y* over *x*: ``trapz(y, x) / (x[-1] - x[0])``.

    :param x: 1-D sweep-axis array.
    :type x: numpy.ndarray
    :param y: 1-D signal array.
    :type y: numpy.ndarray
    :return: Mean value.
    :rtype: float
    """
    x = np.asarray(x, dtype=float)
    y = np.real(np.asarray(y, dtype=float))
    return float(np.trapezoid(y, x) / (x[-1] - x[0]))

def goal_max(x, y):
    """Maximum value of *y*.

    :param x: 1-D sweep-axis array (unused, present for uniform signature).
    :type x: numpy.ndarray
    :param y: 1-D signal array.
    :type y: numpy.ndarray
    :return: max(y).
    :rtype: float
    """
    return float(np.max(np.asarray(y)))
    
def goal_min(x, y):
    """Miniimum value of *y*.

    :param x: 1-D sweep-axis array (unused, present for uniform signature).
    :type x: numpy.ndarray
    :param y: 1-D signal array.
    :type y: numpy.ndarray
    :return: min(y).
    :rtype: float
    """
    return float(np.min(np.asarray(y)))

def goal_x_at_max_y(x, y):
    """*x* value at which ``y`` is maximum

    :param x: 1-D sweep-axis array.
    :type x: numpy.ndarray
    :param y: 1-D signal array.
    :type y: numpy.ndarray
    :return: x at maximum y.
    :rtype: float
    """
    x = np.asarray(x)
    y = np.asarray(y)
    return float(x[np.argmax(y)])

def goal_x_at_min_y(x, y):
    """*x* value at which ``y`` is minimum.

    :param x: 1-D sweep-axis array.
    :type x: numpy.ndarray
    :param y: 1-D signal array.
    :type y: numpy.ndarray
    :return: x at minimum y.
    :rtype: float
    """
    x = np.asarray(x)
    y = np.asarray(y)
    return float(x[np.argmin(y)])

def goal_y_at_x(x0):
    """Return a goal function that interpolates *y* at *x* = *x0*.

    :param x0: Target x value.
    :type x0: float
    :return: ``goal_fn(x, y)`` callable.
    :rtype: callable

    :Example:

    >>> # Value of v(out) at f = 1 kHz across all steps
    >>> traces = sl.ngspice_instr2traces(AC1, goal_fn=sl.goal_y_at_x(1e3))
    """
    def _goal(x, y):
        x = np.asarray(x, dtype=float)
        y = np.real(np.asarray(y, dtype=float))
        return float(np.interp(x0, x, y))
    _goal.__name__ = f"goal_y_at_x({x0!r})"
    return _goal

def goal_x_at_nth_y(y0, n=1):
    """Return a goal function that gives the *x* of the *n*-th crossing of
    *y* = *y0* (linear interpolation between the samples around the
    crossing; *n* counts from 1). Returns ``x[-1]`` (end of sweep) when
    fewer than *n* crossings exist.

    :param y0: The y level whose crossing is sought.
    :type y0: float
    :param n: Which crossing (1 = first).
    :type n: int
    :return: ``goal_fn(x, y)`` callable.
    :rtype: callable
    """
    def _goal(x, y):
        x = np.asarray(x, dtype=float)
        y = np.real(np.asarray(y, dtype=float))
        above = y >= y0
        crossings = np.where(np.diff(above.astype(int)) != 0)[0]
        if len(crossings) < n:
            return float(x[-1])
        i = crossings[int(n) - 1]
        xa, xb = x[i], x[i + 1]
        ya, yb = y[i], y[i + 1]
        if yb == ya:
            return float(xa)
        return float(xa + (y0 - ya) * (xb - xa) / (yb - ya))
    _goal.__name__ = f"goal_x_at_nth_y({y0!r}, {n!r})"
    return _goal


def goal_int(x, y):
    """Integral of *y* over the sweep, :math:`\\int y \\, dx` (trapezoidal).

    :param x: 1-D sweep-axis array.
    :type x: numpy.ndarray

    :param y: 1-D signal array.
    :type y: numpy.ndarray

    :return: the integral.
    :rtype: float
    """
    x = np.asarray(x, dtype=float)
    y = np.real(np.asarray(y, dtype=float))
    return float(np.trapezoid(y, x))


def goal_sum(x, y):
    """Sum of the values of *y* (the sweep axis is not used)."""
    return float(np.sum(np.real(np.asarray(y, dtype=float))))


def goal_rms_noise(x, y):
    """RMS noise from a SQUARED spectral density: :math:`\\sqrt{\\int S\\,df}`.

    The total noise over the simulated band, computed from the spectrum
    itself rather than from NGspice's ``onoise_total``:
    NGspice computes the input-referred total alongside it, which fails when
    the transfer has transmission zeros. NGspice noise runs always set
    ``sqrnoise``, so ``onoise_spectrum`` is in V^2/Hz and this is the RMS
    output noise in V.

    Integration is trapezoidal over the frequency points as simulated, so a
    decade sweep needs enough points per decade to be accurate.

    :param x: 1-D frequency array.
    :type x: numpy.ndarray

    :param y: 1-D SQUARED spectral density (V^2/Hz or A^2/Hz).
    :type y: numpy.ndarray

    :return: RMS value over the band.
    :rtype: float
    """
    return float(np.sqrt(max(goal_int(x, y), 0.0)))


#: the FFT windows, by the names the NGspice instruction already uses for
#: ``specwindow`` (SLiCAPngspice: ``fft={"window": ..., "order": ...}``), so
#: one vocabulary serves both backends
_FFT_WINDOWS = ("none", "rectangular", "hanning", "hamming", "blackman",
                "bartlet", "bartlett", "triangle", "flattop", "gaussian")


def fftWindow(name, n, order=None):
    """The window of *n* samples called *name*, as an array.

    The names are those of the NGspice instruction: "none" or
    "rectangular" (no window), "hanning", "hamming", "blackman",
    "bartlet", "bartlett" or "triangle" (the triangular window),
    "flattop" and "gaussian".

    *order* is the shape of the gaussian window: the number of standard
    deviations between its centre and its edge, so a higher order is a
    narrower window. The default is 2.5. THAT IS SLiCAP's DEFINITION.
    NGspice's ``specwindoworder`` has a formula of its own, so the same
    number does not give the same window there. The other windows take
    no order.

    A window trades resolution for leakage. Two of its numbers matter,
    and :func:`fftSpectrum` applies the right one: the coherent gain
    ``sum(w)`` scales the amplitude of a tone, the noise bandwidth
    ``sum(w^2)`` scales a density.

    The windows are PERIODIC, the form for spectral analysis: a window
    of n samples repeats with period n, so its own spectrum falls on the
    bins. The SYMMETRIC form, which numpy's ``hanning`` and its family
    give and which belongs to filter design, was tried and REVERTED
    (2026-11-28): it made a tone sitting exactly on a bin read 3e-6 too
    high. A gaussian window does not reach zero at its edges whatever
    its form, so with it a tone on a bin still leaks a little.

    :param name: the window, one of the names above
    :type name: str
    :param n: the number of samples
    :type n: int
    :param order: the shape of the gaussian window; None for its default
    :type order: float, NoneType
    :return: the window, shape (n,)
    :rtype: numpy.ndarray
    :raises ValueError: an unknown name, or fewer than one sample
    """
    key = str(name).lower()
    if key not in _FFT_WINDOWS:
        raise ValueError("unknown FFT window %r; SLiCAP has: %s"
                         % (name, ", ".join(_FFT_WINDOWS)))
    n = int(n)
    if n < 1:
        raise ValueError("an FFT window needs at least one sample")
    if key in ("none", "rectangular"):
        return np.ones(n)
    from scipy.signal import windows as _w
    if key == "gaussian":
        return _w.gaussian(n, std=max(n, 2) / (2.0 * float(2.5 if order is None
                                                           else order)),
                           sym=False)
    shape = {"hanning": _w.hann, "hamming": _w.hamming,
             "blackman": _w.blackman, "bartlet": _w.bartlett,
             "bartlett": _w.bartlett, "triangle": _w.bartlett,
             "flattop": _w.flattop}[key]
    return shape(n, sym=False)


def fftSpectrum(y, dt, window="hanning", order=None, density=False):
    """The single-sided spectrum of the real signal *y*, sampled every
    *dt* seconds: ``(f, S)``.

    In words: the signal is multiplied by the window, transformed with
    one real FFT, and scaled so that the answer is either the amplitude
    of a tone or a power density. With *N* the number of samples, w the
    window of :func:`fftWindow` and

        X[k] = sum over n of w[n] y[n] exp(-i 2 pi k n / N),

    the frequencies are f[k] = k / (N dt) for k = 0 ... N//2, and

    - *density* False: S[k] = 2 X[k] / sum(w), COMPLEX. ``abs(S[k])`` is
      the amplitude of a sine on bin k and ``angle(S[k])`` its phase.
      This is what NGspice's ``fft`` gives.
    - *density* True: S[k] = 2 dt abs(X[k])^2 / sum(w^2), REAL, in the
      units of y SQUARED per Hz. Its integral over the band is the mean
      square of y, so the goal function ``RMS_NOISE`` on it gives the
      RMS of y, as it does for a SLiCAP or NGspice noise spectrum.
    - *density* "amplitude": the square root of that density, REAL, in
      the units of y per square root of Hz. It is what a noise floor is
      quoted in. ``RMS_NOISE`` is NOT for it, because that goal function
      integrates a squared density.

    The amplitude density as a third value of *density* was chosen over a
    second argument on 2026-12-09: ``density`` already says "a density",
    and a flag that only has a meaning next to it would allow a
    combination that means nothing.

    The DC bin, and for an even *N* the Nyquist bin, have no mirror bin
    and are not doubled.

    A tone that does not fall on a bin is spread over neighbouring bins
    and reads low; that is what the window limits, and "flattop" limits
    it most.

    :param y: the signal, shape (n,)
    :type y: numpy.ndarray
    :param dt: the sample interval in s
    :type dt: float
    :param window: the window, see :func:`fftWindow`
    :type window: str
    :param order: the shape of the gaussian window
    :type order: float, NoneType
    :param density: False for an amplitude, True for a squared density,
                    "amplitude" for an amplitude density
    :type density: bool, str
    :return: ``(f, S)``, both shape (n//2 + 1,)
    :rtype: tuple
    :raises ValueError: not one signal, fewer than two samples, a
                        sample interval that is not positive, or a
                        *density* that is not False, True or "amplitude"
    """
    if not (isinstance(density, (bool, np.bool_)) or density == "amplitude"):
        raise ValueError("fftSpectrum: density is False, True or "
                         "\"amplitude\", not %r" % (density,))
    y = np.asarray(y, dtype=float)
    if y.ndim != 1:
        raise ValueError("fftSpectrum: give ONE signal, shape (n,)")
    n = y.size
    if n < 2:
        raise ValueError("fftSpectrum: a spectrum needs at least two samples")
    dt = float(dt)
    if not dt > 0.0:
        raise ValueError("fftSpectrum: the sample interval must be positive")
    w = fftWindow(window, n, order)
    X = np.fft.rfft(y * w)
    f = np.fft.rfftfreq(n, dt)
    if density:                       # True or "amplitude": squared density
        S = 2.0 * dt * np.abs(X) ** 2 / np.sum(w ** 2)
    else:
        S = 2.0 * X / np.sum(w)
    S[0] /= 2.0                       # no mirror bin at DC
    if n % 2 == 0:
        S[-1] /= 2.0                  # nor at Nyquist, with an even N
    if density == "amplitude":        # the root of the SQUARED density, last
        S = np.sqrt(S)
    return f, S


_GOAL_FUNCTIONS = [
    ("rms",            goal_rms,        []),
    ("rms noise",      goal_rms_noise,  []),
    ("int",            goal_int,        []),
    ("sum",            goal_sum,        []),
    ("mean",           goal_mean,       []),
    ("max",            goal_max,        []),
    ("min",            goal_min,        []),
    ("y at x",         goal_y_at_x,     [("x0", 1e3)]),
    ("x at max y",     goal_x_at_max_y, []),
    ("x at min y",     goal_x_at_min_y, []),
    ("x at nth y",     goal_x_at_nth_y, [("y0", 0.0), ("n", 1)]),
]

if __name__ == "__main__":
    ini.hz = True
    """
    t = sp.Symbol('t')
    s = sp.Symbol('s')
    k = sp.Symbol('k')
    eps = sp.Symbol('epsilon')
    loopgain_numer   = sp.sympify('-s*(1 + s/20)*(1 + s/40)/2')
    loopgain_denom   = sp.sympify('(s + 1)^2*(1 + s/4e3)*(1 + s/50e3)*(1 + s/1e6)')
    loopgain         = loopgain_numer/loopgain_denom
    servo_info       = findServoBandwidth(loopgain)
    print(servo_info)

    charPoly = s**4+2*s**3+(3+k)*s**2+(1+k)*s+(1+k)
    #charPoly = 10 + 11*s +4*s**2 + 2*s**3 + 2*s**4 + s**5
    #charPoly = s**4-1
    #charPoly = s**5+s**4+2*s**3+2*s**2+s+1
    #roots = _numRoots(charPoly, ini.laplace)
    print(routh(charPoly, eps))

    numer    = sp.sympify('3*f/4+b*s+c*s^2')
    denom    = sp.sympify('a+b*s+c*s^2+d*s^3')
    rational = normalizeRational(numer/denom)
    print(rational)

    gain     = gainValue(numer, denom)
    print(gain)

    M = sp.sympify('Matrix([[0, 0, 0, 0, 0, 1, 0], [0, -2, 0, 0, g_m1, g_m1, 0], [0, 0, -2, g_m2, -g_m2, 0, 0], [0, 1, 0, 1/2*c_i2*s + 1/2/r_o1, -1/2*c_i2*s + 1/2/r_o1, 0, 0], [0, 1, -1, -1/2*c_i2*s + 1/2/r_o1, 1/2*c_i1*s + 1/2*c_i2*s + 1/2/r_o2 + 1/2/r_o1 + 1/2/R, 1/2*c_i1*s, -1/2/r_o2], [1, 0, 0, 0, 1/2*c_i1*s, 1/2*c_i1*s, 0], [0, 0, 1, 0, -1/2/r_o2, 0, 1/2/r_o2 + 1/R_L]])')
    t1=time()
    DME = det(M, method="ME")
    t2 = time()
    print("Minor expansion :", t2-t1, 's')
    DBS = det(M, method="MECPP")
    t3= time()
    print("MECPP           :", t3-t2, 's')

    M = sp.sympify('Matrix([[0, 1, -1, 0, 0], [1, 1/R_GND + 1/R_1, 0, 0, -1/R_1], [-1, 0, 1/R_1, -1/R_1, 0], [0, 0, -1/R_1, 1/R_2 + 1/R_1, -1/R_2], [0, -1/R_1, 0, -1/R_2, 1/R_2 + 1/R_1]])')
    D = det(M)
    t3=time()
    DM = M.det()
    t4 = time()
    print(sp.simplify(DLU-D))
    print(sp.simplify(DM-D))
    print(t2-t1)
    print(t3-t2)
    print(t4-t3)

    ft = ilt(1/D,s,t)
    #expr = sp.sympify("1/(9e-9*s**9 + 8e-8*s**8 + 7e-7*s**7 + 6e-6*s**6 + 5e-5*s^5 + 4e-4*s^4 + 3e-3*s^3 + 2e-2*s^2 + 1e-1*s +1)")

    #P = partFrac(1/D, s)
    #gt = ilt(expr, s, t)
    expr = "1/(s*(s*R*C+1))"
    ht = ilt(expr, s, t)
    Mnew = M.echelon_form()

    M = sp.sympify("Matrix([[0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0], [0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], [0, 0, 0, 0, 0, 0, 0, 0, 0, -1, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0], [0, 0, 0, -158314349441152630406568791890000000000000000000*s**2 - 119366273633481121623000000000000000000000000000000000000*s - 50000000000000000000000000000000000000000000000000000000000, 0, 0, 0, 750000000000000000000000000000000000000000000000000000000000000 - 994718394324345000000000000000000000000000000000000000*s, 7915717472057631520328439594500000000000000000*s**2 + 5968313681674056081150000000000000000000000000000000000*s + 2500000000000000000000000000000000000000000000000000000000, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], [0, 0, 0, 0, -158314349441152630406568791890000000000000000000*s**2 - 119366273633481121623000000000000000000000000000000000000*s - 50000000000000000000000000000000000000000000000000000000000, 0, 750000000000000000000000000000000000000000000000000000000000000 - 994718394324345000000000000000000000000000000000000000*s, 0, 0, 0, 0, -7915717472057631520328439594500000000000000000*s**2 - 5968313681674056081150000000000000000000000000000000000*s - 2500000000000000000000000000000000000000000000000000000000, 0, 0, 7915717472057631520328439594500000000000000000*s**2 + 5968313681674056081150000000000000000000000000000000000*s + 2500000000000000000000000000000000000000000000000000000000, 0, 0, 0, 0, 0], [0, 0, 0, 0, 0, -158314349441152630406568791890000000000000000000*s**2 - 119366273633481121623000000000000000000000000000000000000*s - 50000000000000000000000000000000000000000000000000000000000, 0, 0, 0, 0, 0, 0, 0, 7915717472057631520328439594500000000000000000*s**2 + 5968313681674056081150000000000000000000000000000000000*s + 2500000000000000000000000000000000000000000000000000000000, 0, 0, 750000000000000000000000000000000000000000000000000000000000000 - 994718394324345000000000000000000000000000000000000000*s, 0, 0, 0], [0, 1/200, 0, 0, 0, 0, 677*s/10000000000000 + 1/51000, 0, 0, 0, 0, -s/250000000000, 0, -1/51000, -47*s/10000000000000, 0, 0, 0, 0, 0], [0, 0, -1/200, 0, 0, 0, 0, 449*s/10000000000000 + 1/51000, 0, 0, 0, 0, 0, 0, 0, -39*s/10000000000000 - 1/51000, 0, 0, 0, 0], [0, 0, 0, 1, 0, 0, 0, 0, 51*s/125000000000, 0, 0, 0, 0, 0, 0, -s/2500000000, 0, 0, -s/125000000000, 0], [0, 1, -1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 11*s/50000000000 + 1/1000, 0, 0, 0, 0, 0, 0, 0, -1/1000, 0], [0, 0, 0, 0, -1, 0, -s/250000000000, 0, 0, 0, 0, 11*s/125000000000 + 1/25, -1/25, 0, 0, 0, 0, 0, 0, 0], [0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0, -1/25, 1/25, 0, 0, 0, 0, 0, 0, 0], [0, 0, 0, 0, 0, 1, -1/51000, 0, 0, 0, 0, 0, 0, s/100000000000 + 1/51000, 0, 0, -s/100000000000, 0, 0, 0], [0, 0, 0, 0, 1, 0, -47*s/10000000000000, 0, 0, 0, 0, 0, 0, 0, 47*s/10000000000000 + 1/300, 0, 0, 0, 0, 0], [0, 0, 0, 0, 0, 0, 0, -39*s/10000000000000 - 1/51000, -191833260932509*sqrt(I_D)/100000000000000 - s/2500000000, 0, 0, 0, 0, 0, 0, 96204380357653263*sqrt(I_D)/50000000000000000 + 4439*s/10000000000000 + 101/51000, 0, 0, -287749891398763*sqrt(I_D)/50000000000000000 - s/25000000000, 0], [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, -s/100000000000, 0, 0, 639*s/20000000000000 + 10403/806000000, -1/80600, -59*s/20000000000000 - 1/2000000, 0], [1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, -1/80600, 1/80600, 0, 0], [0, 0, 0, 0, 0, 0, 0, 0, 191833260932509*sqrt(I_D)/100000000000000 - s/125000000000, 0, -1/1000, 0, 0, 0, 0, -96204380357653263*sqrt(I_D)/50000000000000000 - s/25000000000, -59*s/20000000000000 - 1/2000000, 0, 287749891398763*sqrt(I_D)/50000000000000000 + 1019*s/20000000000000 + 46003/6000000, -1/150], [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, -1/150, s/1000000000 + 1/150]])")
    t7 = time()
    D = det(M, method="ME")
    t8 = time()
    print("ME", t8-t7)

    t9 = time()
    D = det(M, method="MECPP")
    t10 = time()
    print("MECPP", t10-t9)

    LG = sp.sympify("-0.00647263929159112*(1.42481097731728e-5*s**2 + s)/(6.46865378347277e-16*s**3 + 2.0274790076825e-8*s**2 + 0.0014352663537982*s + 1.0)")
    print(findServoBandwidth(LG))

    loopgain_numer   = sp.sympify('-s*(1 + s/20)*(1 + s/40)/2')
    loopgain_denom   = sp.sympify('(s + 1)^2*(1 + s/4e3)*(1 + s/50e3)*(1 + s/1e6)')
    loopgain         = loopgain_numer/loopgain_denom
    print(findServoBandwidth(loopgain))

    loopgain         = sp.sympify('100/((1+s/10)*(1+s/20))')
    print(findServoBandwidth(loopgain))

    loopgain         = sp.sympify('0.01*s^2*(1+s^2/20^2)/((1+s)*(1+s/5)*(1+s/200)*(1+s/800)*(1+s/2000))')
    print(findServoBandwidth(loopgain))

    loopgain         = sp.sympify('100*(1+s)*(1+s/10)/(s^2*(1+s^2/100^2)*(1+s/1000))')
    print(findServoBandwidth(loopgain))

    loopgain         = sp.sympify('-8000000000000000000*pi**3/(s*(s**2 + 4000000*pi*s + 8000000000000*pi**2))')
    print(findServoBandwidth(sp.N(loopgain)))

    loopgain         = sp.sympify('100*(1+s)*(1+s/10)/((1+s^3/100^3)*(1+s/1000))')
    print(findServoBandwidth(loopgain))

    loopgain         = sp.sympify('100/(1+s/1000/2/pi)')
    print(findServoBandwidth(loopgain))
    """
    expr = sp.sympify(
        "4*Gamma*T*k*n*(C_i + C_s + c_iss)**2/(C_i**2*g_m) + K_F*(C_i + C_s)**2/(C_OX*C_i**2*c_iss*f**A_F)")
    g_m, c_iss = sp.symbols("g_m, c_iss")
    variables = (g_m, c_iss)
    f, f_min, f_max = sp.symbols("f, f_min, f_max")
    integratedCoeffs = integrated_monomial_coeffs(
        expr, variables, f, f_min, f_max, doit=False, wf=1, method="auto", CDS=False, tau=None, points=1000, numeric=True)
    result = integrate_monomial_coeffs(
        expr, variables, f, f_min, f_max, doit=False, wf=1, method="auto", CDS=False, tau=None, points=1000, numeric=True)
