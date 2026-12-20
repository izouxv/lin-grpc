package main

import (
	"os"

	pb "google.golang.org/grpc/interop/grpc_testing"
	"google.golang.org/protobuf/proto"
	"google.golang.org/protobuf/reflect/protodesc"
	"google.golang.org/protobuf/reflect/protoreflect"
	d "google.golang.org/protobuf/types/descriptorpb"
)

func main() {
	// Flatten only the descriptor graph reachable from TestService for protoc-gen-lin.
	svc := pb.File_grpc_testing_test_proto.Services().ByName("TestService")
	f := &d.FileDescriptorProto{
		Name:    proto.String("interop.proto"),
		Package: proto.String("grpc.testing"),
		Syntax:  proto.String("proto3"),
		Service: []*d.ServiceDescriptorProto{protodesc.ToServiceDescriptorProto(svc)},
	}
	seen := map[protoreflect.FullName]bool{}
	var add func(protoreflect.MessageDescriptor)
	add = func(m protoreflect.MessageDescriptor) {
		if m == nil || m.IsMapEntry() || seen[m.FullName()] {
			return
		}
		seen[m.FullName()] = true
		f.MessageType = append(f.MessageType, protodesc.ToDescriptorProto(m))
		for i := 0; i < m.Fields().Len(); i++ {
			field := m.Fields().Get(i)
			add(field.Message())
			if e := field.Enum(); e != nil && !seen[e.FullName()] {
				seen[e.FullName()] = true
				f.EnumType = append(f.EnumType, protodesc.ToEnumDescriptorProto(e))
			}
		}
	}
	for i := 0; i < svc.Methods().Len(); i++ {
		method := svc.Methods().Get(i)
		add(method.Input())
		add(method.Output())
	}
	data, err := proto.Marshal(&d.FileDescriptorSet{File: []*d.FileDescriptorProto{f}})
	if err != nil {
		panic(err)
	}
	if _, err = os.Stdout.Write(data); err != nil {
		panic(err)
	}
}
