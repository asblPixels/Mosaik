@echo off
rem Mosaik - cle de secours Windows PE : demarrage automatique.
rem Copie dans X:\Windows\System32\startnet.cmd par scripts\creer-cle-secours.ps1.
wpeinit
powershell.exe -NoProfile -ExecutionPolicy Bypass -File X:\Mosaik\secours.ps1
echo.
echo Menu Mosaik ferme. Pour le relancer :
echo   powershell -ExecutionPolicy Bypass -File X:\Mosaik\secours.ps1
echo Pour eteindre : wpeutil shutdown
