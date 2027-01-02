# -*- coding: utf-8 -*-
"""Run by CODESYS when the watcher needs a running script (see _shared.py).

It fetches the function the watcher left in the application domain and hands
it the globals of this script run. The function catches everything: an error
that leaves a script opens an error window that blocks the watcher.
"""
import System

_go = System.AppDomain.CurrentDomain.GetData("mcptoolkit.bridge")
if _go is not None:
    _go(globals())
