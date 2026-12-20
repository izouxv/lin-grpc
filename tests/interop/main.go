package main

import (
	"bytes"
	"context"
	"example.org/interop/pb"
	"fmt"
	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/credentials"
	"google.golang.org/grpc/credentials/insecure"
	"google.golang.org/grpc/encoding/gzip"
	health "google.golang.org/grpc/health/grpc_health_v1"
	"google.golang.org/grpc/metadata"
	ref "google.golang.org/grpc/reflection/grpc_reflection_v1"
	"google.golang.org/grpc/status"
	"google.golang.org/protobuf/proto"
	"google.golang.org/protobuf/types/descriptorpb"
	"io"
	"net"
	"os"
	"sync/atomic"
	"time"
)

var identity string
var attempts atomic.Int64

type transfer struct {
	pb.UnimplementedTransferServer
	rotate func() error
}

func (srv transfer) Echo(ctx context.Context, x *pb.Chunk) (*pb.Chunk, error) {
	switch string(x.Data) {
	case "generation":
		if srv.rotate != nil {
			return nil, status.Error(codes.Internal, "picked draining server")
		}
		return &pb.Chunk{Data: []byte("new")}, nil
	case "id":
		return &pb.Chunk{Data: []byte(identity)}, nil
	case "retry":
		if attempts.Add(1) == 1 {
			return nil, status.Error(codes.Unavailable, "retry")
		}
	case "reject":
		return nil, status.Error(codes.InvalidArgument, "bad + 请求")
	case "slow":
		<-ctx.Done()
		return nil, ctx.Err()
	case "big":
		return &pb.Chunk{Data: bytes.Repeat([]byte("z"), 80000)}, nil
	}
	md, _ := metadata.FromIncomingContext(ctx)
	if len(md["trace-bin"]) > 0 {
		grpc.SetHeader(ctx, metadata.Pairs("seen-bin", md["trace-bin"][0]))
		grpc.SetTrailer(ctx, metadata.Pairs("done", "yes"))
	}
	return x, nil
}
func (transfer) Expand(x *pb.Chunk, s grpc.ServerStreamingServer[pb.Chunk]) error {
	if err := s.Send(x); err != nil {
		return err
	}
	return s.Send(x)
}
func (transfer) Collect(s grpc.ClientStreamingServer[pb.Chunk, pb.Chunk]) error {
	out := &pb.Chunk{}
	for {
		x, err := s.Recv()
		if err == io.EOF {
			return s.SendAndClose(out)
		}
		if err != nil {
			return err
		}
		out.Data = append(out.Data, x.Data...)
	}
}
func (srv transfer) Chat(s grpc.BidiStreamingServer[pb.Chunk, pb.Chunk]) error {
	if push := metadata.ValueFromIncomingContext(s.Context(), "push"); len(push) > 0 && push[0] == "yes" {
		if err := s.Send(&pb.Chunk{Data: []byte("ready")}); err != nil {
			return err
		}
		sent := make(chan error, 1)
		go func() {
			for _, n := range []string{"1", "2", "3"} {
				if err := s.Send(&pb.Chunk{Data: []byte("server" + n)}); err != nil {
					sent <- err
					return
				}
			}
			sent <- nil
		}()
		for _, n := range []string{"1", "2", "3"} {
			x, err := s.Recv()
			if err != nil {
				return err
			}
			if string(x.Data) != "client"+n {
				return status.Error(codes.Internal, "bad client sequence")
			}
		}
		if _, err := s.Recv(); err != io.EOF {
			return status.Error(codes.Internal, "expected client half-close")
		}
		if err := <-sent; err != nil {
			return err
		}
		return s.Send(&pb.Chunk{Data: []byte("done")})
	}
	for {
		x, err := s.Recv()
		if err == io.EOF {
			return nil
		}
		if err != nil {
			return err
		}
		if string(x.Data) == "rotate" && srv.rotate != nil {
			if err := srv.rotate(); err != nil {
				return err
			}
		}
		if err = s.Send(x); err != nil {
			return err
		}
	}
}
func check(err error) {
	if err != nil {
		panic(err)
	}
}
func assert(ok bool) {
	if !ok {
		panic("unexpected response")
	}
}
func main() {
	cert := os.Getenv("CERT")
	var creds credentials.TransportCredentials = insecure.NewCredentials()
	var err error
	if os.Getenv("PORT") == "" {
		if cert != "" {
			creds, err = credentials.NewServerTLSFromFile(cert, os.Getenv("KEY"))
			check(err)
		}
		l, err := net.Listen("tcp4", "127.0.0.1:0")
		check(err)
		s := grpc.NewServer(grpc.Creds(creds))
		// Keep the current Chat RPC alive while a replacement takes new calls.
		addr := l.Addr().String()
		pb.RegisterTransferServer(s, transfer{rotate: func() error {
			go s.GracefulStop()
			for range 100 {
				next, err := net.Listen("tcp4", addr)
				if err != nil {
					time.Sleep(10 * time.Millisecond)
					continue
				}
				replacement := grpc.NewServer(grpc.Creds(creds))
				pb.RegisterTransferServer(replacement, transfer{})
				go replacement.Serve(next)
				return nil
			}
			return status.Error(codes.Unavailable, "replacement did not bind")
		}})
		identity = fmt.Sprint(l.Addr().(*net.TCPAddr).Port)
		fmt.Println(identity)
		check(s.Serve(l))
		return
	}
	if cert != "" {
		creds, err = credentials.NewClientTLSFromFile(cert, "")
		check(err)
	}
	conn, err := grpc.NewClient("127.0.0.1:"+os.Getenv("PORT"), grpc.WithTransportCredentials(creds), grpc.WithDefaultCallOptions(grpc.UseCompressor(gzip.Name)))
	check(err)
	defer conn.Close()
	c := pb.NewTransferClient(conn)
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	ctx = metadata.AppendToOutgoingContext(ctx, "trace-bin", "\x00\xff")
	var h, t metadata.MD
	x := &pb.Chunk{Data: bytes.Repeat([]byte("ab\x00\xff"), 20000)}
	y, err := c.Echo(ctx, x, grpc.Header(&h), grpc.Trailer(&t))
	check(err)
	assert(bytes.Equal(x.Data, y.Data) && h.Get("seen-bin")[0] == "\x00\xff" && t.Get("done")[0] == "yes" && t.Get("intercepted")[0] == "yes")
	fmt.Println("PASS unary gzip and metadata")
	a, err := c.Expand(ctx, x)
	check(err)
	for range 2 {
		v, e := a.Recv()
		check(e)
		assert(bytes.Equal(v.Data, x.Data))
	}
	_, err = a.Recv()
	assert(err == io.EOF)
	fmt.Println("PASS server streaming")
	b, err := c.Collect(ctx)
	check(err)
	check(b.Send(x))
	check(b.Send(x))
	y, err = b.CloseAndRecv()
	check(err)
	assert(bytes.Equal(y.Data, bytes.Repeat(x.Data, 2)))
	fmt.Println("PASS client streaming")
	push, err := c.Chat(metadata.AppendToOutgoingContext(ctx, "push", "yes"))
	check(err)
	ready, err := push.Recv()
	check(err)
	assert(string(ready.Data) == "ready")
	sent := make(chan error, 1)
	go func() {
		for _, n := range []string{"1", "2", "3"} {
			if err := push.Send(&pb.Chunk{Data: []byte("client" + n)}); err != nil {
				sent <- err
				return
			}
		}
		sent <- push.CloseSend()
	}()
	for _, want := range []string{"server1", "server2", "server3", "done"} {
		msg, err := push.Recv()
		check(err)
		assert(string(msg.Data) == want)
	}
	check(<-sent)
	_, err = push.Recv()
	assert(err == io.EOF)
	fmt.Println("PASS duplex server push, concurrent send/receive, half-close and EOF")
	d, err := c.Chat(ctx)
	check(err)
	check(d.Send(x))
	y, err = d.Recv()
	check(err)
	assert(bytes.Equal(y.Data, x.Data))
	_, err = c.Echo(ctx, &pb.Chunk{Data: []byte("reject")})
	assert(status.Code(err) == codes.InvalidArgument && status.Convert(err).Message() == "bad + 请求")
	check(d.Send(x))
	check(d.CloseSend())
	y, err = d.Recv()
	check(err)
	assert(bytes.Equal(y.Data, x.Data))
	_, err = d.Recv()
	assert(err == io.EOF)
	fmt.Println("PASS streaming, multiplex, status")

	hc := health.NewHealthClient(conn)
	healthStatus, err := hc.Check(ctx, &health.HealthCheckRequest{Service: "test.Transfer"})
	check(err)
	assert(healthStatus.Status == health.HealthCheckResponse_SERVING)
	_, err = hc.Check(ctx, &health.HealthCheckRequest{Service: "absent"})
	assert(status.Code(err) == codes.NotFound)
	list, err := hc.List(ctx, &health.HealthListRequest{})
	check(err)
	assert(list.Statuses[""].Status == health.HealthCheckResponse_SERVING)
	watchCtx, stopWatch := context.WithCancel(ctx)
	watch, err := hc.Watch(watchCtx, &health.HealthCheckRequest{})
	check(err)
	current, err := watch.Recv()
	check(err)
	assert(current.Status == health.HealthCheckResponse_SERVING)
	stopWatch()
	rs, err := ref.NewServerReflectionClient(conn).ServerReflectionInfo(ctx)
	check(err)
	check(rs.Send(&ref.ServerReflectionRequest{MessageRequest: &ref.ServerReflectionRequest_ListServices{}}))
	services, err := rs.Recv()
	check(err)
	found := false
	for _, item := range services.GetListServicesResponse().Service {
		if item.Name == "test.Transfer" {
			found = true
		}
	}
	assert(found)
	check(rs.Send(&ref.ServerReflectionRequest{MessageRequest: &ref.ServerReflectionRequest_FileContainingSymbol{FileContainingSymbol: "test.Transfer"}}))
	desc, err := rs.Recv()
	check(err)
	var file descriptorpb.FileDescriptorProto
	check(proto.Unmarshal(desc.GetFileDescriptorResponse().FileDescriptorProto[0], &file))
	assert(file.GetName() == "rpc.proto" && len(file.Service[0].Method) == 4)
	check(rs.CloseSend())
	_, err = rs.Recv()
	assert(err == io.EOF)
	fmt.Println("PASS health Check/List/Watch and reflection")
	_, err = c.Echo(ctx, &pb.Chunk{Data: bytes.Repeat([]byte("x"), 4194305)})
	assert(status.Code(err) == codes.ResourceExhausted)
	fmt.Println("PASS compressed request exceeds decoded limit")

	y, err = c.Echo(ctx, &pb.Chunk{Data: []byte("drain")})
	check(err)
	assert(string(y.Data) == "drain")
}
