package main

import (
    _ "embed"
    "fmt"
    "os"
    "os/exec"
    "path/filepath"
    "syscall"
    "unsafe"
)

//go:embed bootstrap.ps1
var script []byte

func alert(s string) {
    msg, _ := syscall.UTF16PtrFromString(s)
    title, _ := syscall.UTF16PtrFromString("Auto-Clipper")
    syscall.NewLazyDLL("user32.dll").NewProc("MessageBoxW").Call(0, uintptr(unsafe.Pointer(msg)), uintptr(unsafe.Pointer(title)), 0x10)
}
func run() error {
    mode := "Install"
    if len(os.Args) > 1 { switch os.Args[1] {case "--launch": mode="Launch"; case "--update":mode="Update";default:return fmt.Errorf("Unknown launcher option")}}
    self, err := os.Executable(); if err != nil {return err}
    f, err := os.CreateTemp("", "AutoClipper-*.ps1"); if err != nil {return err}
    defer os.Remove(f.Name())
    if _,err=f.Write(script);err!=nil {f.Close();return err}; if err=f.Close();err!=nil{return err}
    system := os.Getenv("SystemRoot"); if system=="" {system="C:\\Windows"}
    ps := filepath.Join(system,"System32","WindowsPowerShell","v1.0","powershell.exe")
    cmd:=exec.Command(ps,"-NoLogo","-NoProfile","-STA","-ExecutionPolicy","Bypass","-File",f.Name(),"-Mode",mode,"-Launcher",self)
    cmd.SysProcAttr=&syscall.SysProcAttr{CreationFlags:0x00000010}
    return cmd.Run()
}
func main(){if err:=run();err!=nil{alert("Auto-Clipper setup did not complete.\n"+err.Error())}}
