@echo off
setlocal enabledelayedexpansion

REM ======================================================================================
REM This batch file compiles Fortran source code in the 'src' directory into a 
REM Python extension module using f2py.
REM
REM Make sure you are running this from a command prompt where 'python' and 'f2py'
REM are available (e.g., an Anaconda Prompt).
REM ======================================================================================

REM Set the name of the Python module to be created.
set "MODULE_NAME=pysiberia"

REM Set the directory containing the Fortran source files.
set "SRC_DIR=src"

REM --- No need to edit below this line ---


REM Collect all Fortran source files from the source directory.
echo Searching for Fortran files in %SRC_DIR%...
set "FORTRAN_FILES=src\siberia-modules.f90 src\layerconstants.f90 src\support.f90 src\openmp-module.f90 src\control.f90 src\inout.f90 src\ctrout.f90 src\layers.f90 src\siberiasetup.f90 src\siberia-compute.f90 src\montecarlo.f90 src\others.f90 src\areaanal.f90 src\channel.f90 src\diranal.f90 src\hydrology.f90 src\mymodels.f90 src\pitanal.f90 src\pvm-dummy.f90 src\rsu.f90 src\sedanal.f90 src\soilanal.f90 src\user-dir.f90 src\user-erosion.f90 src\user-other.f90 src\user-runoff.f90 src\user-uplift.f90 src\siberia.f90"

echo Compiling module '%MODULE_NAME%' with f2py...
echo Files to compile:%FORTRAN_FILES%

REM Run the f2py command.
f2py -h pysiberia.pyf -m %MODULE_NAME% %FORTRAN_FILES% --overwrite-signature


echo Compilation finished. The Python module should be in the current directory.
endlocal

@echo on
