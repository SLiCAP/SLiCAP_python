#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""

SLiCAP formatterfor generating snippets that can be stored as LaTeX files
and included in other LaTeX files.
"""
import os
import sympy as sp
import SLiCAP.SLiCAPconfigure as ini
from SLiCAP.SLiCAPmath import fullSubs, roundN, _checkNumeric, units2TeX, ENG
from pathlib import PureWindowsPath
from SLiCAP.SLiCAPprotos import _BaseFormatter, Snippet, upright_subscripts, _file_listing
from SLiCAP.SLiCAPlex import _sympify
import re


_STATESPACE_PARTS = ("x", "u", "y", "A", "B", "C", "D")


def _stateSpaceLines(ss, parts=None):
    """
    Returns the lines of an aligned display of a state-space realization as a
    list of (name, LHS, RHS) LaTeX strings: the vectors x, u, y as transposed
    rows (one line each), the matrices A, B, C, D one per line. This is the
    lay-out agreed for the book: one align environment, one object per line,
    aligned on the equal sign, never the combined block [[A, B], [C, D]]
    (Anton, 2026-09-11).

    :param ss: state-space realization (SLiCAPstateSpace.StateSpace)
    :param parts: objects to show, a subset of ("x", "u", "y", "A", "B", "C",
                  "D"); defaults to all.
    """
    parts = _STATESPACE_PARTS if parts is None else tuple(parts)
    for part in parts:
        if part not in _STATESPACE_PARTS:
            raise ValueError("unknown state-space part '%s'; use one of %s"
                             % (part, ", ".join(_STATESPACE_PARTS)))
    objs = {"x": ss.x, "u": ss.u, "y": ss.y, "A": ss.A, "B": ss.B, "C": ss.C, "D": ss.D}
    lines = []
    for part in parts:
        if part in ("x", "u", "y"):
            lines.append((part, "\\mathbf{%s}^T" % part, sp.latex(roundN(objs[part]).T)))
        else:
            lines.append((part, "\\mathbf{%s}" % part, sp.latex(roundN(objs[part]))))
    return lines


def _lstlisting(lines, first, option=""):
    """A ``lstlisting`` environment with *lines* as its content, numbered
    from *first*; *option* is the language or style option, or empty."""
    if any("\\end{lstlisting}" in line for line in lines):
        raise ValueError("a listing snippet cannot contain \\end{lstlisting}")
    opts = ([option] if option else []) + ["numbers=left", "firstnumber=%d" % int(first)]
    return ("\\begin{lstlisting}[" + ", ".join(opts) + "]\n"
            + "\n".join(lines) + "\n\\end{lstlisting}\n\n")


class LaTeXformatter(_BaseFormatter):
    """
    Latex formatter. The methods return LaTeX snippets.
        
    :example:
    
    >>> import SLiCAP as sl
    >>> sl.initProject("formatter")
    >>> ltx = sl.LaTeXformatter()   # Creates an instance of a LaTeX formatter
    """
    def __init__(self):
        super().__init__()
        self.format = "latex"
        self.snippet = None

    def netlist(self, netlistFile, lineRange=None, firstNumber=None):
        """
        Creates a LaTeX listing of a netlist file. The snippet holds the
        text of the file as it is when the snippet is made.
        
        :param netlistFile: Name of the netlist file relative to the project circuit directory
        :type netlistFile: str
        
        :param lineRange: range of lines to be included
        :type lineRange: str
        
        :param firstNumber: start number of the displayed line numbers
        :type firstNumber: str
        
        :return: SLiCAP Snippet object
        :rtype: SLiCAP.SLiCAPprotos.Snippet
        
        :example: latex
        
        >>> import SLiCAP as sl
        >>> ltx = sl.LaTeXformatter() # Creates a LaTeX formatter
        >>> latex_netlist = ltx.netlist("myFirstRCnetwork.cir")
        >>> latex_netlist.save("netlist")
        
        This will save a file `netlist.tex` in the `sl.ini.tex_snippets` folder 
        with the following contents:
        
        .. code::
        
            \\textbf{Netlist: myFirstRCnetwork.cir}
            \\begin{lstlisting}[language=ltspice, numbers=left, firstnumber=1]
            <the lines of the netlist>
            \\end{lstlisting}
        
        The netlist file is assumed to reside in the folder given by `sl.ini.cir_path`.
        If you want to include a file from any other location, use: 
        
        >>> ltx.file()
        """
        lines, first = _file_listing(os.path.join(ini.cir_path, netlistFile),
                                     lineRange, firstNumber)
        TEX = '\\textbf{Netlist: ' + netlistFile.replace("_", "\\_") + '}\n\n'
        TEX += _lstlisting(lines, first, 'language=ltspice')
        return Snippet(TEX, self.format)
                
    def elementData(self, circuitObject, label="", caption="", 
                    color="myyellow"):
        """
        Creates a table with data of expanded netlist elements of 
        *circuitObject*.
        If no label AND no caption are given this method returns a LaTeX
        tabular snippet. Else it returns a table snippet.

        :param circuitObject: SLiCAP circuit object that comprises the circuit 
                              data to be listed.
        :type circuitObject: SLiCAP.SLiCAPprotos.circuit
        
        :param label: Reference label for the table. Defaults to an empty 
                      string.
        :type label: str
        
        :param caption: Text that will used as table caption.
        :type caption: str
        
        :param color: Alternate row color name, should be defined in 
                     'preambuleSLiCAP.tex' defaults to 'myyellow'. Use None for
                     no background color.
        :type color: str
        
        :return: SLiCAP Snippet object
        :rtype: SLiCAP.SLiCAPprotos.Snippet
        """
        headerList = ["ID", "Nodes", "Refs", "Model", "Param", "Symbolic", 
                      "Numeric"]
        alignstring= '[c]{lllllll}'
        linesList   = []
        for key in circuitObject.elements.keys():
            el = circuitObject.elements[key]
            line = [key]
            lineItem = ''
            for node in el.nodes:
                lineItem += node + ' '
            line.append(lineItem)
    
            lineItem = ''
            for ref in el.refs:
                lineItem += ref + ' '
            line.append(lineItem)
            line.append(el.model)
            if len(el.params.keys()) == 0:
                line += ['','','']
            else:
                keys = list(el.params.keys())
                for i in range(len(keys)):
                    if i == 0:
                        line.append(keys[i])
                        line.append(el.params[keys[i]])
                        line.append(fullSubs(el.params[keys[i]], 
                                             circuitObject.parDefs))
                        linesList.append(line)
                    else:
                        line = ['','','','']
                        line.append(keys[i])
                        line.append(el.params[keys[i]])
                        line.append(fullSubs(el.params[keys[i]], 
                                             circuitObject.parDefs))
                        linesList.append(line)
        TEX = _TEXcreateCSVtable(headerList, linesList, alignstring, 
                                 label=label, caption=caption, color=color)
        return Snippet(TEX, self.format)

    def parDefs(self, circuitObject, label="", caption="", color="myyellow"):
        """
        Creates a table with parameter definitions of *circuitObject*.
        If no label AND no caption are given this method returns a LaTeX
        tabular snippet. Else it returns a table snippet.

        :param circuitObject: SLiCAP circuit object that comprises the circuit
                              data to be listed.
        :type circuitObject: SLiCAP.SLiCAPprotos.circuit
        
        :param label: Reference label for the table. Defaults to an empty 
                      string.
        :type label: str
        
        :param caption: Text that will used as table caption.
        :type caption: str
        
        :param color: Alternate row color name, should be defined in 
                     'preambuleSLiCAP.tex' defaults to 'myyellow'. Use None for
                     no background color.
        :type color: str
        
        :return: SLiCAP Snippet object
        :rtype: SLiCAP.SLiCAPprotos.Snippet
        """
        
        # WAS A COPY OF elementData(): it listed the ELEMENTS instead of the
        # parameter definitions, so every report calling parDefs() got the
        # wrong table. Rebuilt after the RST/HTML formatters, which have
        # always been correct (Anton, 2026-08-16).
        if len(circuitObject.parDefs) > 0:
            headerList  = ["Name", "Symbolic", "Numeric"]
            alignstring = '[c]{lll}'
            linesList   = []
            for parName in circuitObject.parDefs.keys():
                linesList.append([parName,
                                  circuitObject.parDefs[parName],
                                  fullSubs(circuitObject.parDefs[parName],
                                           circuitObject.parDefs)])
            TEX = _TEXcreateCSVtable(headerList, linesList, alignstring,
                                     label=label, caption=caption,
                                     color=color)
        else:
            TEX = ('{\\textbf{No parameter definitions in: '
                   + circuitObject.title + '}}\n\n')
        return Snippet(TEX, self.format)

    def dictTable(self, dct, head=None, label="", caption="", 
                  color="myyellow", value_fn=None, title=None):
        """
        Creates a table from a dictionary; optionally with a header.
        If no label AND no caption are given this method returns a LaTeX
        tabular snippet. Else it returns a table snippet.

        :param dct: Dictionary with key-value pairs.
        :type circuitObject: dict
        
        :param head: List with names for the key column and the value column, 
                     respectively. List items will be converted to string.
        :type head: list
        
        :param label: Reference label for the table. Defaults to an empty 
                      string.
        :type label: str
        
        :param caption: Text that will used as table caption.
        :type caption: str
                
        :param color: Alternate row color name, should be defined in 
                     'preambuleSLiCAP.tex' defaults to 'myyellow'. Use None for
                     no background color.
        :type color: str
        
        :return: SLiCAP Snippet object
        :rtype: SLiCAP.SLiCAPprotos.Snippet
        
        :example:
            
        >>> import SLiCAP as sl
        >>> 
        >>> sl.initProject("Documentation")
        >>> ltx = sl.LaTeXformatter()
        >>> header = ["name", "age"]
        >>> data   = {"John": 89, Mary: 104}
        >>> ltx.dictTable(data, head=header, caption="Some of my friends").save("friends")
        """
        TEX = None
        if len(dct.keys()) > 0:
            if type(head) == list and len(head) == 2:
                headerList = [str(head[0]), str(head[1])]
            else: 
                headerList  = ["", ""]
            linesList   = []
            alignstring = '[c]{ll}'
            for key in dct.keys():
                line = [key, dct[key]]
                linesList.append(line)
            TEX = _TEXcreateCSVtable(headerList, linesList, alignstring, 
                                     label=label, caption=caption, 
                                     color=color, value_fn=value_fn,
                                     title=title)
        return Snippet(TEX, self.format)
    
    def params(self, circuitObject, label="", caption="", color="myyellow"):
        """
        Creates a table with undefined parameters of *circuitObject*.
        If no label AND no caption are given this method returns a LaTeX
        tabular snippet. Else it returns a table snippet.

        :param circuitObject: SLiCAP circuit object that comprises the circuit 
                              data to be listed.
        :type circuitObject: SLiCAP.SLiCAPprotos.circuit
        
        :param label: Reference label for the table. Defaults to an empty 
                      string.
        :type label: str
        
        :param caption: Text that will used as table caption.
        :type caption: str
        
        :param color: Alternate row color name, should be defined in 
                     'preambuleSLiCAP.tex' defaults to 'myyellow'. Use None for
                     no background color.
        :type color: str
        
        :return: SLiCAP Snippet object
        :rtype: SLiCAP.SLiCAPprotos.Snippet
        """
        if len(circuitObject.params) > 0:
            TEX         = '{\\textbf{Undefined parameters in: ' 
            TEX        += circuitObject.title + '}}\n\n'
            headerList  = ["Name"]
            alignstring = '[c]{l}'
            linesList   = []
            for parName in circuitObject.params:
                linesList.append([parName])
            TEX += _TEXcreateCSVtable(headerList, linesList, alignstring, 
                                      label=label, caption=caption, 
                                      color=color)
        else:
            TEX = '{\\textbf{No undefined parameters in: ' 
            TEX +=  circuitObject.title + '}}\n\n'
        return Snippet(TEX, self.format)

    def pz(self, resultObject, label="", caption="", color="myyellow"):
        """
        Creates a table or tables with results of pole/zero analysis stored in *resultObject*.
        If no label AND no caption are given this method returns a LaTeX
        tabular snippet. Else it returns a table snippet.

        :param resultObject: SLiCAP circuit object that comprises the circuit data to be listed.
        :type resultObject: SLiCAP.SLiCAPinstruction.instruction
        
        :param label: Reference label for the table. Defaults to an empty string.
        :type label: str
        
        :param caption: Text that will used as table caption(s).
        :type caption: str
        
        :param color: Alternate row color name, should be defined in 
                     'preambuleSLiCAP.tex' defaults to 'myyellow'. Use None for
                     no background color.
        :type color: str
        
        :return: SLiCAP Snippet object
        :rtype: SLiCAP.SLiCAPprotos.Snippet
        """
        if resultObject.errors != 0:
            print("pz2TEX: Errors found in instruction.")
            TEX = ''
        elif resultObject.dataType != 'poles' and resultObject.dataType != 'zeros' and resultObject.dataType != 'pz':
            print("pz2TEX: Error: 'pz2RST()' expected dataType: 'poles', 'zeros', or 'pz', got: '{0}'.".format(resultObject.dataType))
            TEX = ''
        elif resultObject.step == True :
            print("pz2TEX: Error: parameter stepping not implemented for 'pz2RST()'.")
            TEX = ''
        else:
            TEX = ''
            if len(resultObject.poles) != 0:
                numericPoles = _checkNumeric(resultObject.poles)
            else:
                numericPoles = True
            if len(resultObject.zeros) != 0:
                numericZeros = _checkNumeric(resultObject.zeros)
            else:
                numericZeros = True
            if numericPoles and numericZeros:
                numeric = True
            else:
                numeric = False
            if numeric:
                alignstring = '[c]{lrrrrr}'
                if ini.hz == True:
                    headerList = ['\\#', '$\\mathrm{Re}\\ [\\mathrm{Hz}]$', '$\\mathrm{Im}\\ [\\mathrm{Hz}]$',
                                  '$f\\ [\\mathrm{Hz}]$', '$Q$']
                else:
                    headerList = ['\\#', '$\\mathrm{Re}\\ [\\mathrm{rad/s}]$', '$\\mathrm{Im}\\ [\\mathrm{rad/s}]$',
                                  '$\\omega\\ [\\mathrm{rad/s}]$', '$Q$']
            else:
                alignstring = '[c]{ll}'
                if ini.hz == True:
                    headerList = ['\\#', '$s\\ [\\mathrm{Hz}]$']
                else:
                    headerList = ['\\#', '$s\\ [\\mathrm{rad/s}]$']
            linesList = []
            if len(resultObject.poles) != 0:
                if numeric:
                    linesList += _numRoots2TEX(resultObject.poles, ini.hz, 'p')
                else:
                    linesList = _symRoots2TEX(resultObject.poles, ini.hz, 'p')
            if len(resultObject.zeros) != 0:
                if resultObject.dataType == 'pz':
                    linesList += [' ']
                if numeric:
                    linesList += _numRoots2TEX(resultObject.zeros, ini.hz, 'z')
                else:
                    linesList += _symRoots2TEX(resultObject.zeros, ini.hz, 'z')
            TEX += _TEXcreateCSVtable(headerList, linesList, alignstring,
                                      label=label, caption=caption,
                                      color=color,
                                      value_fn=None if numeric else exprLatex)
        return Snippet(TEX, self.format)

    def noiseContribs(self, resultObject, label="", caption="", color="myyellow"):
        """
        Creates a table with results of noise analysis stored in *resultObject*.
        If no label AND no caption are given this method returns a LaTeX
        tabular snippet. Else it returns a table snippet.

        :param resultObject: SLiCAP circuit object that comprises the circuit data to be listed.
        :type resultObject: SLiCAP.SLiCAPinstruction.instruction
        
        :param label: Reference label for the table. Defaults to an empty string.
        :type label: str
        
        :param caption: Text that will used as table caption(s).
        :type caption: str
                
        :param color: Alternate row color name, should be defined in 
                     'preambuleSLiCAP.tex' defaults to 'myyellow'. Use None for
                     no background color.
        :type color: str
        
        :return: SLiCAP Snippet object
        :rtype: SLiCAP.SLiCAPprotos.Snippet
        """
        TEX = ''
        if resultObject.dataType == 'noise' and resultObject.step == False:
            detunits = resultObject.detUnits + '**2/Hz'
            if resultObject.srcUnits != None:
                srcunits = resultObject.srcUnits + '**2/Hz'
            # Add a table for source contributions
            linesList = []
            alignstring = '[c]{lll}'
            headerList = ['Name', 'Value' , 'Units']
            linesList = []
            for src in resultObject.onoiseTerms.keys():
                if src[0].upper() == 'I':
                    units = 'A**2/Hz'
                elif src[0].upper() == 'V':
                    units = 'V**2/Hz'
                #units = sp.sympify(units)
                line = [src + ': Value' , resultObject.snoiseTerms[src], units]
                linesList.append(line)
                if resultObject.srcUnits != None:
                    line = [src + ': Source-referred', 
                            resultObject.inoiseTerms[src], srcunits]
                    linesList.append(line)
                line = [src + ': Detector-referred', 
                        resultObject.onoiseTerms[src], detunits]
                linesList.append(line)
            TEX += _TEXcreateCSVtable(headerList, linesList, alignstring, 
                                      unitpos=2, caption=caption, 
                                      label=label, color=color)
        else:
            print('noiseContribs2TEX: Error: wrong data type, or stepped analysis.')
        return Snippet(TEX, self.format)

    def dcvarContribs(self, resultObject, label="", caption="", color="myyellow"):
        """
        Creates a table with results of dcvar analysis stored in *resultObject*.
        If no label AND no caption are given this method returns a LaTeX
        tabular snippet. Else it returns a table snippet.

        :param resultObject: SLiCAP circuit object that comprises the circuit data to be listed.
        :type resultObject: SLiCAP.SLiCAPinstruction.instruction
        
        :param label: Reference label for the table. Defaults to an empty string.
        :type label: str
        
        :param caption: Text that will used as table caption(s).
        :type caption: str
                
        :param color: Alternate row color name, should be defined in 
                     'preambuleSLiCAP.tex' defaults to 'myyellow'. Use None for
                     no background color.
        :type color: str
        
        :return: SLiCAP Snippet object
        :rtype: SLiCAP.SLiCAPprotos.Snippet
        """
        TEX = ''
        if resultObject.dataType == 'dcvar' and resultObject.step == False:
            detUnits = resultObject.detUnits + '**2'
            if resultObject.srcUnits != None:
                srcUnits = resultObject.srcUnits + '**2'
            else:
                srcUnits = ""
            # Add a table for source contributions
            linesList = []
            alignstring = '[c]{lll}'
            headerList = ['Name', 'Value' , 'Units']
            linesList = []
            for src in resultObject.ovarTerms.keys():
                if src[0].upper() == 'I':
                    units = 'A**2'
                elif src[0].upper() == 'V':
                    units = 'V**2'
                #units = sp.sympify(units)
                line = [src + ': Value' , resultObject.svarTerms[src], units]
                linesList.append(line)
                if resultObject.srcUnits != None:
                    line = [src + ': Source-referred', 
                            resultObject.ivarTerms[src], srcUnits]
                    linesList.append(line)
                line = [src + ': Detector-referred', 
                        resultObject.ovarTerms[src], detUnits]
                linesList.append(line)
            TEX += _TEXcreateCSVtable(headerList, linesList, alignstring, 
                                      unitpos=2, caption=caption, label=label, 
                                      color=color)
        else:
            print('dcvarContribs2TEX: Error: wrong data type, or stepped analysis.')
        return Snippet(TEX, self.format)

    def specs(self, specs, specType, label="", caption="", color="myyellow"):
        """
        Creates a table with specifications of type *specType*.
        If no label AND no caption are given this method returns a LaTeX
        tabular snippet. Else it returns a table snippet.

        :param specs: List with SLiCAP.SLiCAPdesignData.specItem objects.
        :type specs: list
        
        :param label: Reference label for the table. Defaults to an empty string.
        :type label: str
        
        :param caption: Table caption.
        :type caption: str
        
        :param color: Alternate row color name, should be defined in 
                     'preambuleSLiCAP.tex' defaults to 'myyellow'. Use None for
                     no background color.
        :type color: str
        
        :return: SLiCAP Snippet object
        :rtype: SLiCAP.SLiCAPprotos.Snippet
        """
        linesList   = []
        alignstring = '[c]{llrl}'
        headerList  = ["name", "description", "value", "units"]
        for specItem in specs:
            if specItem.specType.lower() == specType.lower():
                linesList.append(specItem._specLine())
        if len(linesList) > 0:
            TEX = _TEXcreateCSVtable(headerList, linesList, alignstring, 
                                     unitpos=3, caption=caption, label=label, 
                                     color=color) + '\n'
        else:
            TEX =  "\\textbf{Found no specifications of type: " 
            TEX += specType + ".}\n\n"
        return Snippet(TEX, self.format)

    def eqn(self, LHS, RHS, units="", label="", multiline=False, order=None,
            intlen=0):
        """
        Creates a displayed (numbered) equation.

        :param LHS: Left hand side of the equation.
        :type LHS: str, sympy.Symbol, sympy.Expr

        :param RHS: Right hand side of the equation.
        :type RHS: sympy.Symbol, sympy.Expr

        :param units: Units
        :type units: str
        
        :param label: Reference label for the table. Defaults to an empty string.
        :type label: str
        
        :param multiline: n breaks the equation over multiple lines with n sums
                          or products per line
        :type multiline: int, Bool

        :param order: Order of the terms, see :func:`exprLatex`: None
                      (default) for sympy's ordering, ``'none'`` to keep the
                      order of LHS and RHS, e.g. ``G + s*C`` with matrices.
        :type order: str, NoneType

        :param intlen: Maximum number of digits of the numerator and of the
                       denominator of a rational coefficient that is kept as
                       a fraction, see
                       :func:`SLiCAP.SLiCAPmath.rational2float`. Defaults
                       to 0: all rational coefficients become floats.
        :type intlen: int

        :return: SLiCAP Snippet object
        :rtype: SLiCAP.SLiCAPprotos.Snippet
        
        :example:
            
        >>> import SLiCAP as sl
        >>> import sympy as sp
        >>>
        >>> ltx = sl.LaTeXformatter()
        >>> lhs = sp.sympify("e^(1j*pi)")
        >>> rhs = sp.N(-1)
        >>> ltx.eqn(lhs, rhs, label="nice_eqn").save("nice_eqn")
        """
        try:
            units = units2TeX(units)
        except:
            units = ''
        if type(LHS) == str:
            LHS = _sympify(LHS)
        if type(RHS) == str:
            RHS = _sympify(RHS)
        if multiline:
            TEX = '\n' + sp.multiline_latex(roundN(LHS, intlen=intlen), roundN(RHS, intlen=intlen), 
                                            terms_per_line=multiline,
                                            **({} if order is None else {"order": order}))
            TEX = TEX.replace('\\\\\n', '\\nonumber \\\\\n')
            TEX = TEX.replace('{align*}', '{align}')
            if label != '':
                TEX = TEX.replace('\\end{align}', '\\label{%s}\n\\end{align}'%(label))
            TEX += '\\,\\left[\\mathrm{' + units + '}\\right]\n'
        else:
            TEX = '\\begin{equation}'
            TEX += '\n' + exprLatex(LHS, order, intlen) + ' = ' + exprLatex(RHS, order, intlen)
            if units != '':
                TEX += '\\,\\left[\\mathrm{' + units + '}\\right]'
            TEX += '\n'
            if label != '':
                TEX += '\\label{'+ label + '}\n'
            TEX += '\\end{equation}\n\n'
        return Snippet(TEX, self.format)

    def eqns(self, pairs, label="", order=None, intlen=0):
        """
        Creates one displayed (numbered) equation with several lines: one
        equation per line, aligned on the equal sign, for instance the
        solution of a set of equations.

        :param pairs: The equations: an iterable of (LHS, RHS) pairs, e.g.
                      ``solution.items()`` of a dict returned by
                      ``sympy.solve(..., dict=True)``.
        :type pairs: iterable

        :param label: Reference label of the display. Defaults to an empty
                      string.
        :type label: str

        :param order: Order of the terms, see :func:`exprLatex`.
        :type order: str, NoneType

        :param intlen: Maximum number of digits of the numerator and of the
                       denominator of a rational coefficient that is kept as
                       a fraction, see
                       :func:`SLiCAP.SLiCAPmath.rational2float`.
        :type intlen: int

        :return: SLiCAP Snippet object
        :rtype: SLiCAP.SLiCAPprotos.Snippet

        :example:

        >>> import SLiCAP as sl
        >>> import sympy as sp
        >>>
        >>> x, y = sp.symbols("x y")
        >>> sol = sp.solve([x + y - 3, x - y - 1], [x, y], dict=True)[0]
        >>> ltx = sl.LaTeXformatter()
        >>> ltx.eqns(sol.items(), label="eq-sol").save("sol")
        """
        lines = []
        for LHS, RHS in pairs:
            if type(LHS) == str:
                LHS = _sympify(LHS)
            if type(RHS) == str:
                RHS = _sympify(RHS)
            lines.append(exprLatex(LHS, order, intlen) + ' &= ' + exprLatex(RHS, order, intlen))
        TEX = '\\begin{equation}\n\\begin{aligned}\n'
        TEX += ' \\\\\n'.join(lines) + '\n'
        TEX += '\\end{aligned}\n'
        if label != '':
            TEX += '\\label{' + label + '}\n'
        TEX += '\\end{equation}\n\n'
        return Snippet(TEX, self.format)

    def stateSpace(self, resultObject, label="", parts=None):
        """
        Creates an aligned display of the state-space realization of a
        doStateSpace() result: dx/dt = A x + B u, y = C x + D u. One align
        environment, one object per line aligned on the equal sign: the
        vectors x (states), u (inputs) and y (outputs) as transposed rows,
        then the matrices A, B, C and D. Every line carries its own label
        <label>-x, <label>-u, ..., <label>-D.

        :param resultObject: SLiCAP execution result of doStateSpace().
        :type resultObject: SLiCAP.SLiCAPinstruction.instruction

        :param label: Reference label; each line gets <label>-<name>.
                      Defaults to an empty string (no labels).
        :type label: str

        :param parts: Objects to show: an iterable with a subset of
                      "x", "u", "y", "A", "B", "C", "D". Defaults to all.
        :type parts: iterable, NoneType

        :return: SLiCAP Snippet object
        :rtype: SLiCAP.SLiCAPprotos.Snippet

        :example:

        >>> import SLiCAP as sl
        >>> ltx = sl.LaTeXformatter()
        >>> ss  = sl.doStateSpace(cir)
        >>> ltx.stateSpace(ss, label="ss-RC").save("ss_RC")
        """
        ss = getattr(resultObject, "stateSpace", None)
        if ss is None:
            print("Error: no state-space realization in the result.")
            return Snippet("", self.format)
        lines = _stateSpaceLines(ss, parts)
        TEX = '\\begin{align}\n'
        for k, (name, lhs, rhs) in enumerate(lines):
            TEX += lhs + ' &= ' + rhs
            if label != '':
                TEX += '\\label{%s-%s}' % (label, name)
            TEX += ' \\\\\n' if k < len(lines) - 1 else '\n'
        TEX += '\\end{align}\n\n'
        return Snippet(TEX, self.format)

    def matrixEqn(self, Iv, M, Dv, label="", intlen=0):
        """
        Creates a displayed matrix equation without evaluating it.

        :param Iv: Left hand side of the equation: vector with independent variables
        :type Iv: sympy.Matrix

        :param M: Right hand side of the equation: matrix
        :type M: sympy.Matrix

        :param Dv: Righthand side of the equation: vector with dependent variables
        :type Dv: sympy.Matrix
        
        :param label: Reference label for the table. Defaults to an empty string.
        :type label: str

        :param intlen: Maximum number of digits of the numerator and of the
                       denominator of a rational coefficient that is kept as
                       a fraction, see
                       :func:`SLiCAP.SLiCAPmath.rational2float`. Defaults
                       to 0: all rational coefficients become floats.
        :type intlen: int

        :return: SLiCAP Snippet object
        :rtype: SLiCAP.SLiCAPprotos.Snippet
        """
        TEX =  '\\begin{equation}\n'
        TEX += sp.latex(roundN(Iv, intlen=intlen)) + '=' + sp.latex(roundN(M, intlen=intlen)) + '\\cdot ' 
        TEX += sp.latex(roundN(Dv, intlen=intlen)) + '\n'
        if label != '':
            TEX += '\\label{'+ label + '}\n'
        TEX += '\\end{equation}\n\n'
        return Snippet(TEX, self.format)

    def stepArray(self, stepVars, stepArray, label="", caption="",
                  color="myyellow"):
        """
        Creates a table with step array values. 
        If no label AND no caption are given this method returns a LaTeX
        tabular snippet. Else it returns a table snippet.

        :param stepVars: List with step variables (*str, sympy.Symbol*).
        :type stepVars: list
        
        :param stepArray: List with lists with step values for each step variable
        :type stepArray: List
        
        :param label: Reference label for the table. Defaults to an empty string.
        :type label: str
        
        :param caption: Table caption.
        :type caption: str
        
        :param color: Alternate row color name, should be defined in 
                     'preambuleSLiCAP.tex' defaults to 'myyellow'. Use None for
                     no background color.
        :type color: str
        
        :return: SLiCAP Snippet object
        :rtype: SLiCAP.SLiCAPprotos.Snippet
        """
        numVars = len(stepVars)
        numRuns = len(stepArray[0])
        headerList = [' '] + stepVars
        alignString = '[c]{l'
        for i in range(len(stepVars)):
            alignString += 'l'
        alignString += '}'
        linesList = []
        for i in range(numRuns):
            line = ['Run ' + str(i+1) + ':']
            for j in range(numVars):
                line.append(stepArray[j][i])
            linesList.append(line)
        TEX = _TEXcreateCSVtable(headerList, linesList, alignString, 
                                 label=label, caption=caption, color=color)
        return Snippet(TEX, self.format)

    def coeffsTransfer(self, transferCoeffs, label="", caption="", 
                       color="myyellow"):
        """
        Creates a tablestable that displays the numerator and denominator 
        coefficients of a rational expression. 
        If no label AND no caption are given this method returns a LaTeX
        tabular snippet. Else it returns a table snippet.
        
        :param stepVars: List with step variables (*str, sympy.Symbol*).
        :type stepVars: list
        
        :param stepArray: List with lists with step values for each step variable
        :type stepArray: List
        
        :param label: Reference label for the table. Defaults to an empty string.
        :type label: str
        
        :param caption: Table caption.
        :type caption: str
        
        :param color: Alternate row color name, should be defined in 
                     'preambuleSLiCAP.tex' defaults to 'myyellow'. Use None for
                     no background color.
        :type color: str
        
        :return: SLiCAP Snippet object
        :rtype: SLiCAP.SLiCAPprotos.Snippet
        
        :example:
            
        >>> import SLiCAP as sl
        >>> import sympy as sp
        >>>
        >>> ltx  = sl.LaTeXformatter()
        >>> expr = sp.sympify("A_0*(1+s*b_1)/(((1+s*a_1))*((1+s*a_2)))")
        >>> tr_coeffs = sl.coeffsTransfer(expr)
        >>> ltx.coeffsTransfer(tr_coeffs, 
                               label="tab-coeffs",
                               caption = "numerator and denominator " +
                               "coefficients").save("coeffs")
        """
        (gain, numerCoeffs, denomCoeffs) = transferCoeffs
        num, den = gain.as_numer_denom()
        for i in range(len(numerCoeffs)):
            numerCoeffs[i] *= num
        for i in range(len(denomCoeffs)):
            denomCoeffs[i] *= den
        alignstring = '[c]{ll}'
        headerList = ['Coeff', 'Value']
        linesList = []
        for i in range(len(numerCoeffs)):
            linesList.append([sp.Symbol('b_' + str(i)), numerCoeffs[i]])
        for i in range(len(denomCoeffs)):
            linesList.append([sp.Symbol('a_' + str(i)), denomCoeffs[i]])
        TEX = _TEXcreateCSVtable(headerList, linesList, alignstring, 
                                 label=label, caption=caption, color=color)
        return Snippet(TEX, self.format)

    def file(
        self, fileName, lineRange=None, firstNumber=None, language=None, 
        style=None):
        """
        Creates a LaTeX listing of a file. The snippet holds the text of
        the file as it is when the snippet is made, so the report needs no
        path to the file and compiles from any folder. A path in the
        snippet (`\\lstinputlisting`) was the previous form, REPLACED
        2026-11-09: LaTeX resolved it from the folder the report compiles
        in, which differs per document.
        
        :param fileName: Name of the file. Path is absolute or relative to the 
                         project directory
        :type fileName: str
        
        :param lineRange: lines to be included, 1-based and inclusive:
                          "3-10", "3" or "1-2, 8-10"
        :type lineRange: str
        
        :param firstNumber: displayed number of the first line; defaults to
                            the number of the first included line
        :type firstNumber: str
        
        :param language: SLiCAP built-in languages, or any language the
                         LaTeX listings package knows (python, ...):
                         
                         - ltspice
                         
        :type language: str
        
        :param style: SLiCAP built-in styles:
                         
                         - slicap
                         - latex
                         
        :type style: str
        
        :return: SLiCAP Snippet object
        :rtype: SLiCAP.SLiCAPprotos.Snippet
        """
        lines, first = _file_listing(fileName, lineRange, firstNumber)
        short_name = PureWindowsPath(fileName).parts[-1].replace("_", "\\_")
        TEX = '{\\textbf{File:} ' + short_name + '}\n\n'
        if type(language) == str and len(language) > 0:
            TEX += _lstlisting(lines, first, 'language=%s' % language)
        elif type(style) == str and len(style) > 0:
            TEX += _lstlisting(lines, first, 'style=%s' % style)
        else:
            TEX += _lstlisting(lines, first, '')
        return Snippet(TEX, self.format)

    def expr(self, expr, units="", intlen=0):
        """
        Creates in inline expression. If format='rst', this expression is 
        stored (name = expr) in the file 'substitutions.rst'. 
        The location of this file is given in the file:
            
        SLiCAP.ini -> [projectpaths] -> rst_snippets
        
        :param expr: Expression
        :type expression: sympy.Expr
        
        :param units: Units
        :type units: str

        :param intlen: Maximum number of digits of the numerator and of the
                       denominator of a rational coefficient that is kept as
                       a fraction, see
                       :func:`SLiCAP.SLiCAPmath.rational2float`. Defaults
                       to 0: all rational coefficients become floats.
        :type intlen: int
        """
        try:
            units = units2TeX(units)
        except:
           units = ''
        TEX = '$' + exprLatex(expr, intlen=intlen)
        if units == '':
            TEX += '$ '
        else:
            TEX += '\\left[ \\mathrm{' + units + '} \\right] $ '
        return Snippet(TEX, self.format)

    def eqnInline(self, LHS, RHS, units="", intlen=0):
        """
        Creates in inline equation. If format='rst', this equation is 
        stored (name = equation) in the file 'substitutions.rst'. 
        The location of this file is given in the file:
            
        SLiCAP.ini -> [projectpaths] -> rst_snippets
        
        :param LHS: Left hand side of the equation
        :type LHS: sympy.Expr, str
                
        :param RHS: Right hand side of the equation
        :type RHS: sympy.Expr
        
        :param units: Units
        :type units: str

        :param intlen: Maximum number of digits of the numerator and of the
                       denominator of a rational coefficient that is kept as
                       a fraction, see
                       :func:`SLiCAP.SLiCAPmath.rational2float`. Defaults
                       to 0: all rational coefficients become floats.
        :type intlen: int
        """
        try:
            units = units2TeX(units)
        except:
            units = ''
        if type(LHS) == str:
            LHS = _sympify(LHS)
        if type(RHS) == str:
            RHS = _sympify(RHS)
        TEX = '$' + exprLatex(LHS, intlen=intlen) + '=' + exprLatex(RHS, intlen=intlen)
        if units == '':
            TEX += '$ '
        else:
            TEX += '\\left[ \\mathrm{' + units + '} \\right]$ '
        return Snippet(TEX, self.format)

    def nestedLists(self, headerList, linesList, unitpos=None, caption='', 
                    label='', color="myyellow", value_fn=None, title=None,
                    title_align='c', upright=None):
        """
        Creates and returns a LaTeX table snippet that can be included in a 
        LaTeX document. Each list is converted into a table row and
        must have equal lengths. There can be one column with units. 

        A label can be given as reference and a caption can be added.

        :param headerList: List with column headers.
        :type headerList: list with strings

        :param linesList: List with lists of table data for each table row
        :type linesList: list

        :param unitpos: Position of column with units (will be typesetted with mathrm)
        :type unitpos: int, str

        :param caption: Table caption, defauls to ''
        :type caption: str

        :param label: Table reference label
        :type label: str

        :param color: Alternate row color name, should be defined in 
                     'preambuleSLiCAP.tex' defaults to 'myyellow'. Use None for
                     no background color.
        :type color: str
        
        :return: LaTeX snippet to be included in a LaTeX document
        :rtype: str
        """
        alignstring = "[c]{"
        for item in headerList:
            alignstring += "l"
        alignstring += "}"
        TEX = _TEXcreateCSVtable(headerList, linesList, alignstring, 
                                 unitpos, caption, label, color,
                                 value_fn=value_fn, title=title,
                                 title_align=title_align, upright=upright)
        return Snippet(TEX, self.format)

def sub2rm(textext):
    """
    Converts italic fonts LaTeX subscripts into mathrm fonts (IEEE upright
    subscripts), digits included: identifiers such as a refdes ``R1`` become
    ``R_{\\mathrm{1}}``. Since 2026-09-27 every :class:`Snippet` of a
    math-carrying format sets the subscripts that hold a letter upright by
    itself (:func:`SLiCAP.SLiCAPprotos.upright_subscripts`), leaving numeric
    indices such as ``p_{1}`` alone; this function remains for identifiers
    and for strings built by hand.

    :param textext: LaTeX snippet
    :type textext: str

    :return: Modified LaTeX snippet
    :rtype: str

    :example:

    >>> textext = "\\frac{V_{out}}{V_{in}}"
    >>> print(sub2rm(textext))
    \\frac{V_{\\mathrm{out}}}{V_{\\mathrm{in}}}
    """
    return upright_subscripts(textext, digits=True)


# The single "expression -> display LaTeX" chokepoint. Moved here from
# SLiCAPhtml and made public on 2026-08-16 (Anton): the GUI reached into the
# HTML module for it, which is how the GUI and the reports drifted apart.
def exprLatex(expr, order=None, intlen=0):
    """
    Renders a sympy object as a LaTeX math string, in SLiCAP's display
    notation: scale factors or engineering notation as set by
    ``ini.scalefactors`` / ``ini.eng_notation``, rounded to ``ini.disp``
    digits.

    The order of the terms is sympy's ordering unless ``order`` says
    otherwise. ``order='none'`` keeps the terms in the order in which they
    appear in ``expr``, for instance ``G + s*C`` built as an unevaluated sum
    of matrices, which sympy would print as ``s*C + G``.

    The report formatters (HTML, LaTeX, RST) and the schematic editor all
    typeset values through this function, so a value looks the same in a
    report and on a schematic. Its counterpart for identifiers is
    :func:`symbolLatex`.

    Use :func:`sub2rm` on the result (or on a finished snippet) for IEEE
    upright subscripts.

    :param expr: sympy object (or number) to be rendered.
    :type expr: sympy.Basic, int, float

    :param order: Order of the terms, passed to sympy's ``latex()``:
                  None (default) for sympy's ordering, ``'none'`` to keep
                  the order of ``expr``, or a monomial order such as
                  ``'lex'``.
    :type order: str, NoneType

    :param intlen: Maximum number of digits of the numerator and of the
                   denominator of a rational coefficient that is kept as a
                   fraction, see :func:`SLiCAP.SLiCAPmath.rational2float`.
                   Defaults to 0: all rational coefficients become floats.
    :type intlen: int

    :return: LaTeX math string (without $ delimiters)
    :rtype: str

    :example:

    >>> import sympy as sp
    >>> import SLiCAP as sl
    >>> sl.exprLatex(sp.sympify("2700"))
    '2.700\\cdot 10^{3}'
    """
    settings = {} if order is None else {"order": order}
    if ini.scalefactors or ini.eng_notation:
        expr, exp = ENG(expr, scaleFactors=ini.scalefactors)
        expr = roundN(expr, intlen=intlen)
        if exp != None:
            if ini.scalefactors:
                expr = str(expr) + '\\, \\mathrm{' + str(exp) + '}'
            else:
                expr = str(expr) + '\\cdot 10^{' + str(exp) + '}'
        else:
            expr = sp.latex(expr, **settings)
    else:
        expr = sp.latex(roundN(expr, intlen=intlen), **settings)
    return expr


# Historic private name (used by the HTML formatter and the GUI).
_latex_ENG = exprLatex


def symbolLatex(name):
    """
    Renders an identifier (reference designator, detector name, ...) as a LaTeX
    math symbol name with IEEE upright subscripts (see :func:`sub2rm`).

    The name is turned into a sympy ``Symbol`` and typeset with sympy's ``latex``;
    it is NOT parsed as an expression, so a name such as 'I1P' stays 'I1P' instead
    of being misread as I*peta ('I1e15') by the engineering-notation number
    formatter.

    :param name: identifier string (refdes, detector name, ...)
    :type name: str

    :return: LaTeX math string
    :rtype: str
    """
    return sub2rm(sp.latex(sp.Symbol(str(name))))


# Non-public functions for creating table snippets

def _texText(text):
    """
    Returns the text of a table cell as LaTeX: text with inline maths.

    The text between ``$...$`` spans is plain text: the characters ``%``,
    ``&``, ``#`` and ``_`` are escaped there, unless the author escaped them
    already. A ``$...$`` span is maths and is passed unchanged. So
    "Settling time to 0.1% of final value" and "output voltage at $I_{max}$"
    both render as intended (Anton, 2026-11-04: a '%' started a LaTeX
    comment that swallowed the rest of the row and the next row). An
    unclosed ``$`` is text: it is escaped and shown, so the table never
    breaks.

    :param text: Text of a table cell
    :type text: str

    :return: LaTeX text
    :rtype: str
    """
    parts = re.split(r'(?<!\\)\$', text)
    if len(parts) % 2 == 0:                       # an unclosed $: all text
        parts = [text.replace('$', '\\$')]
    for i in range(0, len(parts), 2):
        parts[i] = re.sub(r'(?<!\\)([%&#_])', r'\\\1', parts[i])
    return '$'.join(parts)


def _TEXcreateCSVtable(headerList, linesList, alignstring, unitpos=None, caption='', label='', color="myyellow", value_fn=None, title=None, title_align='c', upright=None):
    """
    Creates and returns a LaTeX table snippet that can be included in a LaTeX document.

    A label can be given as reference and a caption can be added.

    :param headerList: List with column headers.
    :type headerList: list with strings

    :param linesList: List with lists of table data for each table row
    :type linesList: list

    :param alignstring: LaTeX table align string
    :type alignstring: str

    :param unitpos: Position of column with units (will be typesetted with mathrm)
    :type unitpos: int, str

    :param caption: Table caption, defauls to ''
    :type caption: str

    :param label: Table reference label
    :type label: str

    :param color: Alternate row color name, should be defined in 
                 'preambuleSLiCAP.tex' defaults to 'myyellow'. Use None for
                 no background color.
    :type color: str

    :param title: Optional heading, set bold and CENTERED ACROSS ALL COLUMNS
                  (\\multicolumn) above the header row. Use it for a table
                  title that must not widen the first column. An all-empty
                  headerList emits no header row at all.
    :type title: str, NoneType

    :param value_fn: Optional formatter for non-string (sympy) fields; it
                     receives the sympy object and returns a LaTeX math
                     string (without the $ delimiters). Defaults to None:
                     numeric evaluation and rounding. Pass :func:`exprLatex`
                     to get SLiCAP's engineering notation instead.
    :type value_fn: callable, NoneType

    :param title_align: Alignment of the title across the columns: 'c'
                        (default, bold and centered) or 'l' (flush with the
                        first column, not bold: a heading LINE such as a
                        netlist ``.model`` line).
    :type title_align: str

    :param upright: Index of a column whose STRING fields are identifiers
                    set upright in maths mode (``$\\mathrm{name}$``), e.g.
                    the parameter names of a model definition. Defaults to
                    None: string fields are text.
    :type upright: int, NoneType

    :return: LaTeX snippet to be included in a LaTeX document
    :rtype: str
    """
    if caption != '' or label != '':
        TEX =  '\\begin{table}[h]\n\\centering\n'
    else:
        TEX = ''
    TEX += '\\begin{tabular}' + alignstring + '\n'
    if title:
        if title_align == 'l':
            TEX += ('\\multicolumn{%d}{l}{%s} \\\\ \n'
                    % (len(headerList), title))
        else:
            TEX += ('\\multicolumn{%d}{c}{\\textbf{%s}} \\\\ \n'
                    % (len(headerList), title))
    # An all-empty header list means NO header row (an empty bold row just
    # wasted a line); dictTable's "optionally with a header" now holds.
    if any(str(field).strip() for field in headerList):
        for field in headerList:
            if type(field) == str:
                TEX += '\\textbf{' + field + '} & '
            else:
                TEX += '$\\mathbf{' + sp.latex(roundN(field)) + '}$ & '
        TEX = TEX[:-2] + '\\\\ \n'
    j = 0
    for line in linesList:
        i = 0
        if not j%2 and color != None:
            TEX += '\\rowcolor{%s}\n'%(color)
        for field in line:
            if unitpos != None and i == int(unitpos):
                TEX += '$\\mathrm{' + units2TeX(field) + '}$ &'
            elif upright != None and i == int(upright) and type(field) == str:
                TEX += ('$\\mathrm{' + field + '}$ &') if field != '' else ' &'
            elif type(field) == str:
                if field != '':
                    # No font-size switch: the size of a table is the
                    # document's business, not the data's. It used to write
                    # '\\small{...}' per cell, which a LaTeX document can
                    # neither override nor carry to another target - and in
                    # an HTML or RST rendering it means nothing at all.
                    # A document that wants a smaller table sets that on
                    # the table. (Anton, 2026-11-29.)
                    TEX += _texText(field) + ' &'
                else:
                    TEX += ' &'
            elif value_fn is not None:
                TEX += '$' + value_fn(field) + '$ &'
            else:
                TEX += '$' + sp.latex(roundN(sp.N(field))) + '$ &'
            i += 1
        TEX = TEX[:-2] + ' \\\\ \n'
        j += 1
    TEX += '\\end{tabular}\n'
    if caption != '' or label != '':
        TEX += '\\caption{' + caption + '}\n'
        if label != '':
            TEX += '\\label{' + label + '}\n'
        TEX += '\\end{table}\n\n'
    return TEX

def _numRoots2TEX(roots, Hz, pz):
    """
    Returns a list of lists with row data for the creation of a LaTeX table
    with numeric poles or zeros.

    :param roots: List with numeric roots
    :type roots: List with (complex) numbers

    :param Hz: True if frequencies must be displayed in Hz, False for rad/s.
    :type Hz: Bool

    :param pz: Identifier prefix: 'p' ofr poles 'z' for zeros.
    :type pz: str

    :return: List of lists with data of poles or zeros
    :rtype: list
    """
    lineList = []
    i = 0
    for root in roots:
        i += 1
        if Hz:
            root  = sp.N(root/2/sp.pi)
        else:
            root  = sp.N(root)
        realpart  = roundN(sp.re(root))
        imagpart  = roundN(sp.im(root))
        frequency = roundN(sp.Abs(root))
        Q = roundN(frequency/(2*sp.Abs(realpart)))
        if imagpart == 0:
            line = [sp.Symbol(pz + '_' + str(i)), realpart, imagpart, frequency]
        else:
            line = [sp.Symbol(pz + '_' + str(i)), realpart, imagpart, frequency, Q]
        lineList.append(line)
    return lineList

def _symRoots2TEX(roots, Hz, pz):
    """
    Returns a list of lists with row data for the creation of a LaTeX table
    with symbolic poles or zeros.

    :param roots: List with symbolic roots
    :type roots: List with sympy expressions

    :param Hz: True if frequencies must be displayed in Hz, False for rad/s.
    :type Hz: Bool

    :param pz: Identifier prefix: 'p' ofr poles 'z' for zeros.
    :type pz: str

    :return: List of lists with data of poles or zeros: the name and the
             expression of each root, as sympy objects.
    :rtype: list
    """
    lineList = []
    i = 0
    for root in roots:
        i += 1
        if Hz == True:
            line = [sp.Symbol(pz + '_' + str(i)), root/2/sp.pi]
        else:
            line = [sp.Symbol(pz + '_' + str(i)), root]
        lineList.append(line)
    return lineList
